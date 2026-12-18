# Análise de viabilidade — Sistema de Lançamento Automático de Editais no Google Sheets

**Veredito: VIÁVEL, com ajustes.** Não há bloqueio técnico no plano. A pilha
(FastAPI + PyMuPDF/pdfplumber + python-docx + gspread + SQLite + watchdog +
APScheduler) é madura e adequada ao volume decidido (10 editais/semana, Windows,
1 aba ordenada por data, lançamento direto com revisão só em alerta).

Os riscos não são de tecnologia, e sim de **qualidade de extração** e de
**decisões ainda abertas** (provedor de IA, ordenação da aba, origem dos arquivos).

## 1. Verificação neste computador (16/12/2026)

| Item | Situação encontrada | Impacto |
|---|---|---|
| SO / RAM | Windows 11 Pro, ~15,8 GB RAM | Acima do mínimo de 4 GB do plano |
| Disco C: | ~74 GB livres | Suficiente; Docker + LibreOffice consumiriam boa parte |
| Python / pip | Não instalado (atalho da Store sem binário) | Instalar Python 3.11+ via `winget` — 10 min |
| Docker, Tesseract, LibreOffice, Git | Não localizados no PATH | Todos instaláveis via `winget`; nenhum é obrigatório no MVP (ver §3) |
| Pasta do projeto | Vazia | Começo limpo, sem dívida técnica |

## 2. O que está certo no plano

- **IA para extração + regras para conferência**: correto. Cada órgão redige de
  um jeito; regex puro erraria. A IA localiza por contexto, as regras validam
  formato (dd/mm/aaaa, HH:MM, `90012/2026`) e a conta Mensal × Meses.
- **SQLite para histórico**: correto e suficiente para 10/semana — evita
  duplicidade por hash e por chave Pregão+Órgão sem um banco servidor.
- **Painel local em localhost:8000 com revisão**: correto para 1 operador.
  Sem exposição à internet, sem autenticação na Fase 1.
- **Teste de qualidade com 15–20 editais já lançados à mão**: é a etapa mais
  importante do plano. Sem ela, o "lançamento direto" da decisão nº 2 não é seguro.
- **Custos de infraestrutura**: APIs do Google Sheets/Drive gratuitas neste
  volume; custo de IA estimado em poucos dólares/mês para ~40 editais/mês
  (depende do modelo e de enviar só trechos relevantes, como o plano já prevê).

## 3. Ajustes recomendados (dado Windows, 10/semana, imagem rara)

1. **Google Drive: usar a pasta sincronizada localmente, se já houver.**
   Se o Drive for sincronizado no PC (Drive para Desktop), a pasta vira pasta
   local e o `watchdog` cobre os dois casos — elimina a Drive API, a conta de
   serviço no Drive e um agendador inteiro da Fase 2. Drive API só se fizerem
   questão de uma pasta que não existe neste PC.
2. **Imagem/OCR: começar pela visão do modelo de IA, não pelo Tesseract.**
   Como imagem é rara, mandar as páginas relevantes ao LLM multimodal tende a
   ser mais preciso (tabelas de valores) e evita instalar/manter Tesseract no
   Windows (instalador terceirizado + dados `por`). Tesseract fica como Fase 3
   opcional, se o volume de escaneados crescer.
3. **Instalação: NSSM ou Agendador de Tarefas, não Docker.**
   Docker no Windows exige WSL2/Hyper-V — peso e complexidade desnecessários
   num único PC. Serviço do Windows via NSSM (ou tarefa no logon) resolve.
4. **"1 aba ordenada por data" conflita com append simples.**
   Acrescentar no fim é fácil e seguro; inserir na posição ordenada exige
   `insert_row`/reordenação via API, com risco de quebrar fórmulas e de
   corrida com edição manual simultânea. Decidir antes de construir:
   append + ordenação manual/filtro, ou inserção ordenada com trava.
5. **`.doc` antigo e ZIP com senha**: deixar para a Fase 3. `.doc` exige
   LibreOffice (~700 MB) só para converter; ZIPs de portal às vezes vêm com
   senha e vários anexos — identificar o "edital principal" é heurística
   frágil e deve cair em revisão manual quando houver dúvida.
6. **Colunas novas não entram "de graça"**: o plano diz que criar coluna na
   planilha a inclui na extração sem código. Isso só vale se o cabeçalho for
   autoexplicativo para o prompt. Coluna ambígua ou renomeada quebra a
   extração silenciosamente — manter um dicionário cabeçalho → instrução
   versionado no código, com a planilha como fonte apenas da ordem/presença.

## 4. Riscos campo a campo (13 colunas do plano)

- **Alta confiança esperada**: Data, Horário, Nº do Pregão, Órgão, UASG/processo.
- **Confiança média**: Site (a plataforma nem sempre está escrita no PDF —
  às vezes só na URL do portal), Tipo de Disputa (terminologia varia),
  Cidade/UF do local de execução (pode diferir da sede do órgão).
- **Confiança média-baixa — onde o teste de qualidade importa**:
  - *Serviços (predial × escolar)*: muitos objetos são "limpeza predial de
    unidades escolares" — a classificação é ambígua por natureza. Definir a
    regra de desempate com quem lança hoje.
  - *Valores*: editais por lote/posto ou anuais confundem Mensal/Global;
    a regra Mensal × Meses só vale com vigência uniforme. Divergência deve
    gerar alerta (como o plano já prevê), nunca correção automática silenciosa.
  - *Observações*: sem checklist fechado (vistoria, garantia, ME/EPP,
    sigiloso...), a IA resumirá de um jeito diferente a cada vez. Fixar o
    roteiro no prompt.

> **Atenção ao "lançamento direto" (decisão nº 2):** confiança autodeclarada
> por LLM não é bem calibrada. O modo automático só deve ser liberado depois
> que o teste com os 15–20 editais atingir precisão alta nos campos
> principais — e mesmo assim, todo campo obrigatório ausente/divergente
> derruba o edital para revisão. A Fase 1 deve nascer em modo revisão.

## 5. Pré-requisitos que faltam para começar (bloqueantes externos)

1. **Planilha**: ID/link e cabeçalhos exatos (ou uma cópia de modelo), e
   decisão sobre a ordenação (§3.4). Acesso via conta de serviço do Google
   (planilha compartilhada com o e-mail da conta) **ou** login OAuth do usuário.
2. **Amostra de validação**: 15–20 editais (PDF/Word) já lançados à mão, com
   o resultado esperado na planilha. Sem isso não há como calibrar o prompt.
3. **Provedor de IA**: escolher 1 (Claude, GPT ou Gemini) e providenciar a
   chave de API com faturamento. Para este volume, qualquer modelo "pequeno"
   com saída JSON estruturada basta; o custo é marginal perto da economia
   de lançamento manual.
4. **Origem dos arquivos**: confirmar se haverá pasta do Drive sincronizada
   neste PC (§3.1) e qual pasta local será vigiada.

## 6. Cronograma

Os prazos do plano são realistas **a partir** do recebimento dos itens do §5:
MVP (upload manual → extração → revisão → Sheets) é a fase que valida tudo;
automação (watchdog/Drive) e robustez (OCR/ZIP/.doc) vêm depois, com o modo
automático só após o teste de qualidade aprovado.

## Conclusão

**Pode construir.** O plano está tecnicamente sound; os ajustes acima são de
simplificação e de calibração, não de arquitetura. Próximo passo: providenciar
os 4 itens do §5 para iniciar o MVP.

---

## Adendo — aplicação das recomendações (16/12/2026)

Decisões do usuário: planilha `1amAC…K4lA0` (gid `1103361643`) com ordenação
**manual**; editais já lançados estão na planilha; provedor **Gemini**; pasta
vigiada `C:\Users\comercial001\Desktop\03 - PREGÕES 2027`.

MVP construído nesta pasta (`app/`, `scripts/`, `tests/`, `README.md`):

- [x] **1. Drive = pasta local** — `watchdog` sobre `WATCH_FOLDER` (apontar para
  a pasta do Drive sincronizada quando existir; nenhum código muda).
- [x] **2. Sem Tesseract por ora** — PDF escaneado/imagem via visão do Gemini.
- [x] **3. Sem Docker** — `scripts\iniciar.ps1` + tarefa agendada no logon
  (`scripts\instalar_tarefa_agendada.ps1`). *Registro da tarefa negado nesta
  sessão sem elevação (acesso negado); rodar o script como Administrador.*
  *Atualização: a pedido do usuário, inicialização com o Windows foi aplicada
  via atalho `EditaisSheets.lnk` na pasta Inicializar do usuário atual
  (`scripts\instalar_inicializacao.ps1`, sem administrador), conferido alvo/argumentos.*
- [x] **4. Ordenação manual** — somente *append* ao fim da aba; nunca ordena/insere.
- [x] **5. Modo revisão por padrão** — `AUTO_LAUNCH=false`; automático só sem
  nenhum motivo bloqueante (campos ausentes, confiança < 0,75, divergência,
  fora de escopo, duplicado, regex).
- [x] **6. Dicionário de cabeçalhos versionado** — `app/fields.py`; cabeçalho
  sem apelido gera alerta e fica vazio.
- [x] Divergência Mensal×Meses alerta sem sobrescrever; global ausente é
  calculado com aviso; sigiloso zera valores; duplicidade por hash + Pregão+Órgão;
  ZIP ranqueia o edital principal; anexos/`.xlsx` ignorados na varredura.

**Validação executada** (servidor real, banco isolado em temp, edital real da
pasta): 18 testes unitários OK; extração por regex (sem chave Gemini ainda)
reconheceu Nº do Pregão, data da sessão e cláusulas (vistoria/garantia/ME-EPP)
dos 4 pregões da pasta, travando tudo em revisão; varredura da pasta resultou
em 5 novos + 1 duplicado reconhecido, 3 anexos e 3 `.xlsx` ignorados.
Planilha: leitura retornou **401** (privada) — falta o `credentials.json` da
conta de serviço compartilhado como Editor (passo a passo no `README.md`).
*Atualização (mesmo dia): `credentials.json` instalado e planilha compartilhada —
`GET /api/sheets/headers` retornou 200 com os 13 cabeçalhos mapeados. A aba real
tem cabeçalhos na **linha 5** (título + painel de contadores acima), colunas
manuais Empresa/Situação/Legenda e Serviços como `Predial`/`Escolar`; o sistema
foi ajustado a essas convenções (`GOOGLE_SHEET_HEADER_ROW=5`).*

**Pendentes do usuário:** `GEMINI_API_KEY` no `.env` (health ainda indica
não configurada); rodada do teste de qualidade comparando com as linhas já
lançadas antes de ligar o `AUTO_LAUNCH`.

**Backup centralizado (mesmo dia):** criada a pasta irmã `projeto-IA-backups`
(01-banco-de-dados, 02-planilha, 03-configuracao/SEGREDOS-RESTRITO,
04-arquivos-uploads, 05-codigo, 06-manifestos com SHA-256). Backup completo
manual via `scripts\backup.ps1`; automático de banco+planilha na subida
diária e após cada lançamento (`app/backups.py`). Primeiro backup completo
executado e hashes conferidos. Projeto renomeado para `projeto-IA` no mesmo dia.
