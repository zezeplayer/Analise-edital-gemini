# Sistema de Lançamento Automático de Editais no Google Sheets

Servidor local (FastAPI) que recebe editais em PDF/Word/ZIP/imagem, extrai os
campos da planilha com o **Gemini** (JSON estruturado + trechos de evidência),
valida pelas regras de negócio e grava **uma linha ao final da aba** do Google
Sheets. Nasce em **modo revisão**: nada é lançado direto enquanto houver alerta.

## O que foi aplicado (recomendações da análise de viabilidade)

| Recomendação | Como ficou |
|---|---|
| 1. Drive = pasta local sincronizada | O `watchdog` vigia `WATCH_FOLDER`. Se o Drive for sincronizado neste PC, aponte a variável para a pasta sincronizada — nenhum código muda. |
| 2. OCR/Tesseract depois | PDF escaneado/imagem vai direto ao modelo multimodal do Gemini. Tesseract só se o volume de escaneados crescer. |
| 3. Sem Docker | Instalação como **tarefa agendada no logon** (`scripts\instalar_tarefa_agendada.ps1`). |
| 4. Ordenação manual da aba | Só existe *append* no fim da aba. O sistema nunca ordena nem insere no meio. |
| 5. Lançamento automático com critérios | `AUTO_LAUNCH=false` é o padrão do código/`.env.example`. Com `true`/`always`/`clean` (=guarded), só lança sozinho se TODAS passarem: confiança geral (média dos 13 campos) ≥ `AUTO_MIN_CONFIANCA` (padrão 95%), Mensal×Meses = Global (±R$0,10), data válida e futura, sem duplicidade pregão+código na planilha e nenhum obrigatório vazio/"Não localizado". Falhou qualquer uma: fica em Revisar/Verificar com o motivo, sem gravar nada. A planilha só recebe linhas novas; excluir/limpar vale só para o sistema. |
| 6. Coluna nova não entra “de graça” | O significado de cada cabeçalho fica em `app/fields.py` (dicionário versionado). Cabeçalho sem apelido gera alerta e fica vazio — nunca chute silencioso. |
| Divergência de valores | Alerta em Observações e revisão obrigatória; o valor do edital é mantido. Global ausente é calculado (Mensal×Meses) com aviso. |
| Orçamento sigiloso | Valores em branco + “Orçamento sigiloso” em Observações. |
| Sem duplicar | Hash SHA-256 do arquivo + chave Nº do Pregão + Órgão normalizada. |
| ZIP/anexos | ZIP é aberto, o edital principal é ranqueado pelo nome e os demais são listados no alerta. Na varredura da pasta, anexos óbvios (modelo de declaração, planilha de custos…) e `.xlsx` são ignorados. `.doc` antigo pede conversão manual (LibreOffice entra só se necessário). |

## Instalação (Windows)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\instalar.ps1
```

Isso instala o Python 3.12 via `winget` (se faltar), cria `.venv`, instala as
dependências e cria o `.env` a partir de `.env.example`.

## Configuração obrigatória

### 1. Chave do Gemini
Em <https://aistudio.google.com/apikey> crie a chave e coloque em `GEMINI_API_KEY`
no `.env` (nunca compartilhe esse arquivo). Sem chave, o sistema roda com
extração por regex **somente em modo revisão** — útil para testar o painel.

### 2. Acesso à planilha (conta de serviço do Google)
1. Em <https://console.cloud.google.com>, crie (ou reuse) um projeto.
2. Ative a **Google Sheets API** (APIs e serviços → Biblioteca).
3. Em IAM e administração → Contas de serviço, crie uma conta de serviço.
4. Nessa conta: **Chaves → Adicionar chave → Criar nova chave (JSON)**. Baixe o
   arquivo e salve como `credentials.json` **nesta pasta**.
5. Abra o `credentials.json` e copie o campo `client_email`.
6. Na planilha, clique em **Compartilhar** e dê permissão de **Editor** a esse
   e-mail. (Sem isso, a leitura dos cabeçalhos retorna 401 — foi o que aconteceu
   na verificação inicial, planilha privada.)
7. Confira no `.env`: `GOOGLE_SHEET_ID` e `GOOGLE_SHEET_GID` já vêm preenchidos
   com o link informado. Se um dia criar outra aba, ajuste o GID ou use
   `GOOGLE_SHEET_TAB_TITLE` com o nome exato da aba.

Nesta planilha os cabeçalhos ficam na **linha 5** (linha 1 = título, linhas 2–4 =
painel de contadores), por isso `GOOGLE_SHEET_HEADER_ROW=5` no `.env`. As colunas
**Empresa**, **Situação** e **Legenda** são manuais (ficam em branco no lançamento)
e **Serviços** usa os rótulos: `Ar Condicionado`, `Cadeado/Fechadura`, `Playground`, `Academia`, `Portaria`, `Vigilância` e `Recepção`.
**Cód. e Processo** recebe **somente o código numérico da UASG** (ex.: `180313`) —
sem o prefixo “UASG” e sem o número do processo administrativo.
Os cabeçalhos são lidos na hora de lançar (botão de teste:
`GET /api/sheets/headers`, no painel aparece o estado da configuração).
Cabeçalhos esperados (os do plano): Data, Horário, Nº do Pregão, Site, Serviços,
Órgão, Cód. e Processo, Cidade / Estado, Observações, Valor Mensal (R$), Meses,
Valor Global (R$), Tipo de Disputa.

## Rodar

```powershell
powershell -ExecutionPolicy Bypass -File scripts\iniciar.ps1
```

Abra <http://127.0.0.1:8000> (só neste computador, sem senha — não exponha à rede).

- **Enviar edital**: arraste arquivos para a área pontilhada.
- **Ler pasta vigiada**: registra os arquivos de `WATCH_FOLDER` que ainda não
  estão no banco (pula anexos e `.xlsx`). Arquivos **novos** que caírem na pasta
  são processados automaticamente pelo vigia.
- **Revisão**: cada campo mostra a confiança da IA e o trecho do edital de onde
  saiu (vermelho = confiança < 0,75). Corrija, salve e clique em
  **Lançar na planilha** (acrescenta no fim da aba e guarda o nº da linha).
- **Histórico**: tudo fica no SQLite (`data/editais.db`); faça cópia de backup
  dele periodicamente.
- **Iniciar com o Windows**: `scripts\instalar_inicializacao.ps1` (atalho na pasta
  Inicializar do usuário atual, sem administrador — já aplicado nesta máquina;
  remover com `-Remover`). Alternativa com elevação: `scripts\instalar_tarefa_agendada.ps1`
  (tarefa agendada no logon; nesta sessão o registro foi negado por permissão).

## Modo automático com critérios (AUTO_LAUNCH=true/always/clean)

Fluxo sem operador: arquivo na pasta vigiada (ou enviado) → Gemini extrai →
regras validam → **só lança sozinho se todos os critérios passarem**
(confiança geral ≥ `AUTO_MIN_CONFIANCA`, conta mensal×meses, data futura,
obrigatórios preenchidos, sem duplicidade pregão+código na planilha) e
dispara backup. Falhou qualquer critério: o item fica na Fila (Revisar ou
Verificar) com o motivo amarelo — nada vai para a planilha até o lançamento
manual. Na subida, a varredura retenta falhas do Gemini, relança os que
agora passam e varre a pasta vigiada (hash/nome já lançados são ignorados,
inclusive pelo histórico em `historico/AAAA-MM.jsonl`). Para voltar ao modo
manual: `AUTO_LAUNCH=false` no `.env` e reiniciar. O limite é
`AUTO_MIN_CONFIANCA=95` no `.env` (o topo mostra “Lançar sozinho se ≥ 95%”).

## Fila, Histórico e exclusão

- **Fila** (lateral): só o que precisa de atenção — aguardando, processando,
  revisar, verificar e erro. Item lançado sai da fila na hora.
- **Histórico** (arquivo `historico/AAAA-MM.jsonl`, um registro por lançamento
  com tipo automatico/manual e confiança geral): busca por pregão/órgão/arquivo
  e seletor Hoje/Ontem/Este mês/Tudo.
- **Excluir do sistema** (marcar itens no Histórico → barra vermelha → modal
  de confirmação com a lista exata): backup completo antes, remove só do
  histórico do sistema — **a planilha do Google não é alterada**. Não há mais
  botão de “limpar histórico”: a fila se limpa sozinha e a limpeza diária
  só garante os registros no arquivo.
- **Planilha de teste**: defina `SPREADSHEET_ID` no `.env` (tem precedência
  sobre `GOOGLE_SHEET_ID`; vazio = nenhum lançamento é feito). Para voltar à
  real, remova a linha `SPREADSHEET_ID`.

## Anotações do painel (Comentário e Observações operacionais)

Além dos 13 campos que vão para a planilha, cada item tem duas anotações **só do painel** (nunca são gravadas na aba):

- **Comentário** — automático do edital: só os itens de atenção/providência (solicitar vistoria, garantia exigida, divergência de valores, campos não localizados, baixa confiança…). Editável na revisão antes de lançar.
- **Observações operacionais** — manual, para o dia a dia: faltas, substituições, coberturas, remanejamentos. Editável a qualquer momento, inclusive depois do lançamento ("Salvar anotações"), sem mexer na planilha.
- **Observações na planilha** — padronizadas para postos/unidades quando constam no edital (ex.: `104 postos, 33 unidades (escolares e sede)`), buscados no objeto/texto completo; sem quantitativos explícitos, volta à checklist curta (vistoria/garantia/ME-EPP/não localizado) para não ficar em branco. A checklist completa de atenção também aparece no Comentário do painel.

## Teste de qualidade (antes de ligar o AUTO_LAUNCH)

1. Separe os editais já lançados à mão (a pasta vigiada atual tem 4 pregões:
   PE 90017/2026, PE 167/2026, PE 01/2027 e PE 125/2026).
2. Envie cada edital principal pelo painel e corrija **sem olhar** a planilha.
3. Compare campo a campo com a linha já lançada na planilha; anote acertos/erros.
4. Ajuste as instruções em `app/fields.py` até os campos principais (Data,
   Horário, Nº do Pregão, Órgão, valores) ficarem praticamente perfeitos.
5. Só então considere `AUTO_LAUNCH=true` no `.env` — e mesmo assim, qualquer
   alerta continua derrubando o item para revisão.

## Estrutura

```
app/main.py            servidor + API + painel
app/fields.py          dicionário cabeçalho -> instrução (manter atualizado)
app/ai_extractor.py    Gemini (texto/visão) + fallback regex
app/validators.py      formatos, contas e regras de negócio
app/extractors.py      PDF/Word/ZIP/imagem, seleção de trechos
app/processing.py      pipeline e lançamento (append manual)
app/sheets_client.py   gspread + conta de serviço
app/watcher.py         watchdog da pasta + varredura sob demanda
scripts/               instalar / iniciar / tarefa agendada no logon
tests/                 regras e extratores (python -m unittest discover -s tests)
```

## Backup no GitHub (somente código)

É possível — e recomendado — espelhar **código e documentação** num repositório
**privado** no GitHub. Dados e segredos **não** vão para o GitHub: `.env`,
`credentials.json`, `data/` (banco e editais) e `.venv/` estão no `.gitignore`,
e `scripts\github_push.ps1` bloqueia qualquer inclusão acidental deles. O
histórico do git grava tudo para sempre; segredo commitado uma vez não sai
“apagando” depois.

Primeira vez (interativo, no seu navegador):
```powershell
gh auth login
git config user.name "Seu Nome"
git config user.email "voce@dominio"
powershell -ExecutionPolicy Bypass -File scripts\github_push.ps1
```
O script cria o repositório privado `projeto-IA` e envia. Depois disso, repetir
o mesmo comando de `github_push.ps1` envia as novidades de código/documentação.

Os backups de **dados** (banco, planilha em CSV, uploads, segredos) continuam
apenas na pasta local de backups descrita abaixo — publicar esse material em
git, mesmo privado, guardaria cópias inteiras a cada rodada no histórico e
exporia dados comerciais sem necessidade.

## Backup da operação

Espaço dedicado **fora** da pasta do projeto, na pasta irmã `projeto-IA-backups`
(ao lado desta pasta), organizada assim:

- `01-banco-de-dados` — cópias datadas do SQLite (últimas 30);
- `02-planilha` — exportação CSV da aba inteira + metadados (últimas 30);
- `03-configuracao\SEGREDOS-RESTRITO` — cópias de `.env` e `credentials.json`
  (pasta sensível: trate como segredo, nunca compartilhe);
- `04-arquivos-uploads` — ZIPs dos editais recebidos (últimos 10);
- `05-codigo` — ZIP do código-fonte sem `.venv`/dados/segredos (últimos 10);
- `06-manifestos` — manifesto de cada rodada com tamanho e SHA-256 de cada arquivo.

Automático: backup de banco + planilha **na subida do servidor** (se ainda não
houve um hoje) e **após cada lançamento** na planilha. Manual completo
(incluindo código e uploads):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\backup.ps1
```

Procedimento de restauração em `LEA-ME.md` dentro da pasta de backups.

## Problemas comuns

- **401 ao ler a planilha** → planilha não compartilhada com o `client_email`
  da conta de serviço (passo 6 acima).
- **“credentials.json não encontrado”** → salve o JSON nesta pasta ou ajuste
  `GOOGLE_SERVICE_ACCOUNT_JSON` no `.env`.
- **PDF escaneado voltou vazio** → sem chave do Gemini a visão não roda; ou
  configure a chave ou envie a versão com texto.
- **Porta 8000 ocupada** → feche o outro painel ou rode com outra porta:
  `python -m uvicorn app.main:app --port 8001`.
