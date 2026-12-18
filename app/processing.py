"""Pipeline: arquivo -> texto -> extração (Gemini/regex) -> validação ->
lançamento automático (só com todos os critérios) ou revisão, ou manual.
A planilha só recebe linhas NOVAS — nada aqui apaga/altera linhas existentes."""
import logging
import threading
from pathlib import Path

log = logging.getLogger("editais.processing")

from app import db
from app.ai_extractor import extract_fields
from app.config import get_settings
from app.extractors import (
    UnsupportedFormatError,
    extract_text,
    extract_zip,
    sha256_of,
)
from app.validators import evaluate_auto_launch, normalize_cod_processo, validate_and_normalize


class DuplicateLaunchError(Exception):
    pass


def register_file(path: Path, source: str, stored_path: Path | None = None) -> tuple[int, bool]:
    """Registra pelo hash do arquivo. Hash repetido devolve o item existente
    (não cria duplicado, não reprocessa). Consulta também o HISTÓRICO
    permanente (hash e, como segunda checagem, nome) antes de processar:
    arquivo já lançado é ignorado, mesmo após reiniciar o servidor."""
    file_hash = sha256_of(path)
    from app import history

    hist = history.find_by_hash_or_name(get_settings(), file_hash, path.name)
    if hist:
        existing = db.get_by_hash(file_hash)
        if existing:
            return existing["id"], False
        # Histórico sem item no banco (ex.: restore só dos arquivos JSONL):
        # registra como já lançado, sem reprocessar.
        new_id, created = db.create_item(file_hash, path.name, source, stored_path or path)
        if created:
            db.update_item(
                new_id, status="launched", data=hist.get("dados") or {},
                confidence=hist.get("confianca") or {}, evidence=hist.get("evidencia") or {},
                flags=hist.get("flags") or {}, alerts=hist.get("alertas") or [],
                sheet_row=hist.get("linha_planilha"), launched_at=hist.get("data_hora_lancamento") or "",
                launch_type=hist.get("tipo") or "manual")
        return new_id, False
    return db.create_item(file_hash, path.name, source, stored_path or path)


def _effective_file(item: dict, settings) -> tuple[Path, list[str]]:
    """ZIP: extrai e escolhe o edital principal por pontuação do nome,
    avisando quando há mais de um candidato (revisão)."""
    path = Path(item["stored_path"])
    if path.suffix.lower() != ".zip":
        return path, []
    from app.extractors import edital_score

    dest = settings.extracted_dir / item["file_hash"][:16]
    extracted = extract_zip(path, dest)
    if not extracted:
        raise UnsupportedFormatError("ZIP sem nenhum PDF/Word/imagem dentro.")
    ranked = sorted(extracted, key=lambda p: edital_score(p.name), reverse=True)
    alerts = []
    if len(ranked) > 1:
        alerts.append(
            "ZIP com vários arquivos: edital principal identificado como "
            f"'{ranked[0].name}' (pontuação {edital_score(ranked[0].name)}). "
            f"Candidatos: {', '.join(p.name for p in ranked)}. Conferir se é o correto.")
    return ranked[0], alerts


def _should_retry_extraction(alerts, attempts: int) -> bool:
    """Falha transitória do Gemini (503 'alta demanda', 429, 5xx) não pode
    estacionar o item em revisão para sempre: retenta sozinho até 3 vezes."""
    return attempts < 4 and any(str(a).startswith("Falha no Gemini") for a in (alerts or []))


def _retry_delay(attempts: int) -> int:
    return (30, 90, 180)[min(max(attempts - 1, 0), 2)]


def _schedule_extraction_retry(item_id: int, attempts: int) -> None:
    def _retry():
        current = db.get_item(item_id)
        if current and current["status"] == "needs_review" and _should_retry_extraction(
                current.get("alerts"), int((current.get("flags") or {}).get("tentativas_extracao") or 0)):
            process_item(item_id)

    threading.Timer(_retry_delay(attempts), _retry).start()


def process_item(item_id: int) -> None:
    settings = get_settings()
    item = db.get_item(item_id)
    if not item or item["status"] == "launched":
        return
    attempts = int((item.get("flags") or {}).get("tentativas_extracao") or 0) + 1
    alerts: list[str] = []
    try:
        db.update_item(item_id, status="processing", error="")
        effective, zip_alerts = _effective_file(item, settings)
        alerts.extend(zip_alerts)
        text_result = extract_text(effective)
        extracted = extract_fields(
            text_result=text_result, file_path=effective, settings=settings,
            filename_hint=f"{item['filename']} {effective.name}")
        alerts.extend(extracted["extra_alerts"])
        if extracted["source"] != "gemini" and extracted["source"] != "gemini-visao":
            alerts.append("Extração sem IA (regex): todos os campos devem ser conferidos.")
        clean, val_alerts, flags = validate_and_normalize(
            extracted["data"], extracted["confidence"], extracted["flags"],
            confidence_threshold=settings.confidence_threshold,
            extra_alerts=alerts)
        alerts = val_alerts

        flags["tentativas_extracao"] = attempts

        # Metadados de paginação (painel "Trecho do edital · pág. X de Y").
        src_flags = extracted.get("flags") or {}
        if src_flags.get("paginas_total"):
            flags["paginas_total"] = int(src_flags["paginas_total"])
        if src_flags.get("evidencia_paginas"):
            flags["evidencia_paginas"] = {
                k: int(v) for k, v in src_flags["evidencia_paginas"].items() if v}

        # ZIP com dúvida de candidato também força revisão.
        if zip_alerts and len(zip_alerts[0]) > 0 and "vários arquivos" in zip_alerts[0]:
            flags["force_review"] = True
            flags["force_review_reasons"] = list(flags.get("force_review_reasons", [])) + ["zip_multiplos_candidatos"]

        # Duplicidade pela chave Pregão+Órgão (além do hash do arquivo).
        dup = db.find_duplicate(clean.get("orgao"), clean.get("num_pregao"), exclude_id=item_id)
        if dup:
            alerts.append(
                f"Possível duplicado: item #{dup['id']} ({dup['filename']}, status {dup['status']}) "
                "tem o mesmo Nº do Pregão + Órgão.")
            flags["force_review"] = True
            flags["force_review_reasons"] = list(flags.get("force_review_reasons", [])) + ["duplicado_prego_orgao"]
            flags["duplicate_of"] = dup["id"]

        # Critérios do lançamento automático (confiança geral, conta, data,
        # obrigatórios — duplicidade na planilha conferida logo abaixo).
        auto_ok, auto_reasons, checks, overall = evaluate_auto_launch(
            clean, extracted["confidence"], flags,
            min_conf_pct=settings.auto_min_confianca)
        if dup and auto_ok:
            auto_ok = False
            checks["duplicidade"] = False
            if dup.get("status") == "launched" and dup.get("sheet_row"):
                auto_reasons = list(auto_reasons) + [f"Pregão já existe na linha {dup['sheet_row']}"]
            else:
                auto_reasons = list(auto_reasons) + [f"Pregão já existe no item #{dup['id']}"]
        flags["confianca_geral"] = overall
        flags["checagens"] = checks
        flags["auto_reasons"] = auto_reasons
        flags["auto_ok"] = auto_ok
        if settings.auto_launch and auto_ok:
            sheet_dup_row = None
            try:
                from app.sheets_client import find_sheet_duplicate_by_cod

                sheet_dup_row = find_sheet_duplicate_by_cod(
                    settings, clean.get("num_pregao"), clean.get("cod_processo"))
            except Exception as exc:
                from app.sheets_client import SheetsNotConfigured

                if isinstance(exc, SheetsNotConfigured):
                    sheet_dup_row = -1
                else:
                    log.warning("Checagem de duplicidade (pregão+código) falhou: %s", exc)
                    sheet_dup_row = -1
            if sheet_dup_row:
                checks["duplicidade"] = False
                auto_ok = False
                flags["checagens"] = checks
                flags["auto_ok"] = False
                if sheet_dup_row > 0:
                    flags["linha_duplicada"] = sheet_dup_row
                    auto_reasons = list(auto_reasons) + [f"Pregão já existe na linha {sheet_dup_row}"]
                else:
                    auto_reasons = list(auto_reasons) + ["Planilha inacessível para checagem de duplicidade"]
                flags["auto_reasons"] = auto_reasons

        db.update_item(
            item_id,
            data=clean, confidence=extracted["confidence"], evidence=extracted["evidence"],
            flags=flags, alerts=alerts, extraction_source=extracted["source"])

        if _should_retry_extraction(alerts, attempts):
            db.update_item(item_id, status="needs_review")
            log.warning("Item #%s: Gemini indisponível — retentativa automática %s em %ss.",
                        item_id, attempts, _retry_delay(attempts))
            _schedule_extraction_retry(item_id, attempts)
            return

        # Lançamento automático: só com TODOS os critérios (confiança geral,
        # conta, data futura, obrigatórios, sem duplicidade pregão+código).
        # Falhou qualquer um: fica em Revisar com o motivo — nada vai à planilha.
        if settings.auto_launch and flags.get("auto_ok"):
            try:
                launch_item(item_id, launch_type="automatico")
                return
            except Exception as exc:
                alerts = alerts + [f"Lançamento automático falhou ({exc}); item aguarda revisão."]
                db.update_item(item_id, status="needs_review", alerts=alerts)
                return
        db.update_item(item_id, status="needs_review"
                       if settings.auto_launch or flags["force_review"]
                       else "extracted")
    except UnsupportedFormatError as exc:
        db.update_item(item_id, status="error", error=str(exc), alerts=alerts + [str(exc)])
    except FileNotFoundError:
        db.update_item(item_id, status="error", error="Arquivo não encontrado (a pasta foi movida/esvaziada?).")
    except Exception as exc:  # nunca derrubar o servidor por um edital ruim
        db.update_item(item_id, status="error", error=f"{exc.__class__.__name__}: {exc}", alerts=alerts)


def launch_item(item_id: int, launch_type: str = "manual") -> int | None:
    """Insere uma linha NOVA na seção do mês da sessão, marca launched com o
    tipo (automatico/manual) e anexa o registro ao histórico permanente.
    Nunca apaga/altera linhas existentes. Erros de configuração do Google
    propagam para a API responder 503 com a instrução."""
    from app.sheets_client import SheetsNotConfigured, append_row

    item = db.get_item(item_id)
    if not item:
        raise ValueError("Item não encontrado.")
    if item["status"] == "launched":
        raise DuplicateLaunchError("Este edital já foi lançado.")
    # Trava permanente: mesmo que o banco tenha um valor antigo/manual no campo,
    # a planilha recebe SOMENTE o código numérico da UASG (ex.: 180313).
    data = dict(item["data"] or {})
    normalized_cod = normalize_cod_processo(data.get("cod_processo"))
    if data.get("cod_processo") != normalized_cod:
        data["cod_processo"] = normalized_cod
        db.update_item(item_id, data=data)
        item = db.get_item(item_id)
    dup = db.find_duplicate(item["data"].get("orgao"), item["data"].get("num_pregao"), exclude_id=item_id)
    if dup and dup["status"] == "launched":
        raise DuplicateLaunchError(
            f"Já existe lançamento do mesmo Pregão+Órgão no item #{dup['id']} (linha {dup.get('sheet_row')}).")
    settings = get_settings()
    # Duplicidade contra a planilha real (inclui linhas lançadas manualmente
    # antes do sistema existir — o banco local não as enxerga).
    try:
        from app.sheets_client import SheetsNotConfigured as _SNC
        from app.sheets_client import find_sheet_duplicate

        sheet_dup_row = find_sheet_duplicate(
            settings, item["data"].get("orgao"), item["data"].get("num_pregao"),
            item["data"].get("cod_processo"), item["data"].get("cidade_estado"))
    except Exception as exc:
        from app.sheets_client import SheetsNotConfigured

        if isinstance(exc, SheetsNotConfigured):
            raise
        log.warning("Checagem de duplicidade na planilha falhou para o item #%s: %s", item_id, exc)
        sheet_dup_row = None
    if sheet_dup_row:
        raise DuplicateLaunchError(
            f"Este pregão já consta na planilha (linha {sheet_dup_row}) — não lançada duplicata.")
    try:
        row_number, _headers, unknown, inserted = append_row(settings, item["data"])
    except SheetsNotConfigured:
        raise
    if inserted:
        # A inserção deslocou as linhas abaixo: acerta o sheet_row já guardado.
        db.shift_launched_rows(row_number - inserted + 1, inserted)
    alerts = list(item["alerts"])
    if unknown:
        alerts.append("Colunas da planilha sem mapeamento (ignoradas): " + ", ".join(unknown) +
                      ". Adicione o apelido em app/fields.py se a coluna deve ser preenchida.")
    db.update_item(item_id, status="launched", sheet_row=row_number,
                   launched_at=db.now_iso(), alerts=alerts, launch_type=launch_type)
    try:
        from app import history

        history.append_history(db.get_item(item_id), launch_type, settings)
    except Exception:
        log.exception("Falha ao registrar no histórico permanente (lançamento já gravado na planilha).")
    try:
        from app import backups

        backups.schedule_data_backup(settings, f"apos-lancamento-item-{item_id}")
    except Exception:
        log.exception("Falha ao agendar backup pós-lançamento (lançamento já gravado na planilha).")
    return row_number


def auto_launch_pending(items=None, launcher=None, auto_mode=None) -> dict:
    """Varredura GUARDADA dos itens parados: revalida e lança automaticamente
    só os que passam em TODOS os critérios (confiança geral >= limite, conta
    mensal×meses, data futura, obrigatórios, sem duplicidade pregão+código na
    planilha). Os demais ficam em Revisar com os motivos registrados."""
    if items is None:
        items = db.list_items(limit=10000)
    if launcher is None:
        launcher = launch_item
    settings = get_settings()
    mode = auto_mode if auto_mode is not None else getattr(settings, "auto_mode", "off")
    counts = {"launched": 0, "skipped_force": 0, "skipped_duplicate": 0,
              "skipped_regex": 0, "failed": 0}
    if mode == "off":
        return counts
    for item in reversed(list(items)):
        if item.get("status") not in ("needs_review", "extracted"):
            continue
        clean, alerts, flags = validate_and_normalize(
            item.get("data") or {}, item.get("confidence") or {}, item.get("flags") or {},
            confidence_threshold=settings.confidence_threshold,
            preserve_observacoes=True, preserve_comentario=True)
        for ancillary in ("paginas_total", "evidencia_paginas", "tentativas_extracao"):
            if ancillary in (item.get("flags") or {}):
                flags[ancillary] = item["flags"][ancillary]
        auto_ok, auto_reasons, checks, overall = evaluate_auto_launch(
            clean, item.get("confidence") or {}, flags,
            min_conf_pct=settings.auto_min_confianca)
        flags["confianca_geral"] = overall
        flags["checagens"] = checks
        if item.get("extraction_source") not in ("gemini", "gemini-visao"):
            # Sem análise real (regex): nunca lança — aguarda retentativa do Gemini.
            flags["auto_ok"] = False
            flags["auto_reasons"] = list(auto_reasons)
            db.update_item(item["id"], data=clean, alerts=alerts, flags=flags, status="needs_review")
            counts["skipped_regex"] += 1
            continue
        if auto_ok:
            try:
                from app.sheets_client import find_sheet_duplicate_by_cod

                dup_row = find_sheet_duplicate_by_cod(
                    settings, clean.get("num_pregao"), clean.get("cod_processo"))
            except Exception as exc:
                log.warning("Varredura: checagem de duplicidade falhou para o item #%s: %s", item["id"], exc)
                dup_row = -1
            checks["duplicidade"] = dup_row is None
            if dup_row:
                auto_ok = False
                if dup_row > 0:
                    flags["linha_duplicada"] = dup_row
                    auto_reasons = list(auto_reasons) + [f"Pregão já existe na linha {dup_row}"]
                else:
                    auto_reasons = list(auto_reasons) + ["Planilha inacessível para checagem de duplicidade"]
        flags["auto_ok"] = auto_ok
        flags["auto_reasons"] = auto_reasons
        flags["checagens"] = checks
        if not auto_ok:
            db.update_item(item["id"], data=clean, alerts=alerts, flags=flags, status="needs_review")
            counts["skipped_duplicate" if not checks.get("duplicidade", True) else "skipped_force"] += 1
            continue
        db.update_item(item["id"], data=clean, alerts=alerts, flags=flags)
        try:
            launcher(item["id"], launch_type="automatico")
            counts["launched"] += 1
        except DuplicateLaunchError as exc:
            db.update_item(item["id"], status="needs_review",
                           alerts=list(alerts) + [str(exc)])
            counts["skipped_duplicate"] += 1
        except Exception as exc:
            log.warning("Varredura automática: falha ao lançar item #%s: %s", item["id"], exc)
            counts["failed"] += 1
    return counts


def retry_failed_extractions(items=None) -> int:
    """Itens estacionados por falha transitória do Gemini são reprocessados
    sozinhos na varredura de subida (sem custo se já esgotaram as tentativas)."""
    if items is None:
        items = db.list_items(limit=10000)
    if not get_settings().gemini_configured:
        return 0
    retried = 0
    for item in reversed(list(items)):
        if item.get("status") != "needs_review":
            continue
        failed = item.get("extraction_source") == "regex-fallback" or any(
            str(a).startswith("Falha no Gemini") for a in (item.get("alerts") or []))
        if failed:  # uma tentativa por subida, sem teto: quando o Gemini voltar, analisa
            process_item(item["id"])
            retried += 1
    return retried


def schedule_auto_launch_pending() -> None:
    def run():
        try:
            retried = retry_failed_extractions()
            try:
                from app import history

                history.backfill_history()
            except Exception:
                log.exception("Backfill do histórico na subida falhou.")
            counts = auto_launch_pending()
            log.info("Varredura automática de pendentes: retentativas=%s lançamentos=%s", retried, counts)
        except Exception:
            log.exception("Varredura automática de pendentes falhou.")

    threading.Thread(target=run, daemon=True).start()


def process_in_background(item_id: int) -> None:
    threading.Thread(target=process_item, args=(item_id,), daemon=True).start()
