"""Estatísticas reais do painel (cards + sparklines dos últimos 14 dias),
calculadas das datas já gravadas no histórico."""
from datetime import datetime, timedelta


def _parse(value, tz):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=tz)


def build_stats(items: list[dict], now: datetime | None = None) -> dict:
    now = now or datetime.now().astimezone()
    tz = now.tzinfo
    today = now.date()
    yesterday = today - timedelta(days=1)

    launched_today = launched_yesterday = 0
    launched_today_auto = launched_today_manual = 0
    failures_24h = 0
    failures_7d = 0
    review_seconds = []
    days = [(today - timedelta(days=offset)) for offset in range(13, -1, -1)]
    series = {d.isoformat(): {"dia": d.strftime("%d/%m"), "lancados": 0, "recebidos": 0, "falhas": 0} for d in days}

    cutoff = now - timedelta(hours=24)
    for item in items:
        created = _parse(item.get("created_at"), tz)
        updated = _parse(item.get("updated_at"), tz)
        launched = _parse(item.get("launched_at"), tz)
        if created and created.date().isoformat() in series:
            series[created.date().isoformat()]["recebidos"] += 1
        if item.get("status") == "error":
            if updated and updated >= cutoff:
                failures_24h += 1
            if updated and updated >= now - timedelta(days=7):
                failures_7d += 1
            if updated and updated.date().isoformat() in series:
                series[updated.date().isoformat()]["falhas"] += 1
        if launched:
            if launched.date() == today:
                launched_today += 1
                if item.get("launch_type") == "automatico":
                    launched_today_auto += 1
                else:
                    launched_today_manual += 1
            elif launched.date() == yesterday:
                launched_yesterday += 1
            if launched.date().isoformat() in series:
                series[launched.date().isoformat()]["lancados"] += 1
            if created and launched >= created:
                review_seconds.append((launched - created).total_seconds())

    avg = round(sum(review_seconds) / len(review_seconds)) if review_seconds else None
    return {
        "lancados_hoje": launched_today,
        "lancados_hoje_automaticos": launched_today_auto,
        "lancados_hoje_manuais": launched_today_manual,
        "lancados_ontem": launched_yesterday,
        "delta_hoje": launched_today - launched_yesterday,
        "aguardando_revisao": sum(1 for i in items if i.get("status") in ("needs_review", "extracted")),
        "processando": sum(1 for i in items if i.get("status") in ("queued", "processing")),
        "falhas_24h": failures_24h,
        "falhas_7d": failures_7d,
        "tempo_medio_revisao_seg": avg,
        "series_14d": list(series.values()),
    }
