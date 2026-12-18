"""Dicionário cabeçalho -> instrução de extração (versionado no código).

Recomendação aplicada: a planilha define presença/ordem das colunas, mas o
significado de cada cabeçalho mora aqui. Renomear um cabeçalho na planilha
para algo que não esteja nos apelidos (HEADER_ALIASES) faz a coluna sair
vazia com alerta — nunca silenciosamente errada.
"""
import re
import unicodedata

# (chave canônica, rótulo do plano, onde está no edital, instrução/formato para a IA)
FIELD_SPECS = [
    ("data", "Data", "Data da sessão pública / abertura das propostas",
     "Formato dd/mm/aaaa. É a data da sessão de abertura/disputa, não a data de publicação do edital, de assinatura ou de vigência."),
    ("horario", "Horário", "Horário da sessão (horário de Brasília)",
     "Formato HH:MM em 24h. Se constar 'horário de Brasília', use esse horário como está escrito."),
    ("num_pregao", "Nº do Pregão", "Número do pregão eletrônico",
     "Ex.: 90012/2026. Mantenha número e ano como no edital (a validação normaliza separadores)."),
    ("site", "Site", "Plataforma da disputa",
     "Uma dentre: Compras.gov.br, BLL, Licitanet, Portal de Compras Públicas, BNC, Licitações-e, ou outra plataforma nomeada no edital. Se não estiver explícita no documento, confiança baixa."),
    ("servicos", "Serviços", "Objeto da licitação — tipo de serviço contratado",
     "Somente um destes rótulos exatos: 'Ar Condicionado', 'Cadeado/Fechadura', 'Playground', 'Academia', 'Portaria', 'Vigilância' ou 'Recepção'. Classifique pelo serviço principal do objeto: manutenção/instalação de ar-condicionado -> 'Ar Condicionado'; cadeados/fechaduras/controle de acesso -> 'Cadeado/Fechadura'; playground/parquinho -> 'Playground'; academia/equipamentos de ginástica -> 'Academia'; portaria/vigia de portaria -> 'Portaria'; vigilância/vigilância patrimonial -> 'Vigilância'; recepção/atendimento na recepção -> 'Recepção'. Se o objeto citar mais de um, escolha o preponderante e use confiança <= 0.6. Se o objeto NÃO corresponder a nenhum desses serviços, deixe servicos nulo e marque objeto_fora_escopo=true nas flags."),
    ("orgao", "Órgão", "Órgão ou entidade que contrata",
     "Nome por extenso, sem apenas a sigla quando o nome completo aparecer no preâmbulo."),
    ("cod_processo", "Cód. e Processo", "Código UASG do órgão comprador",
     "PADRÃO FIXO desta coluna: somente o código numérico da UASG, exatamente como no edital (ex.: '180313'). Não inclua o texto 'UASG' nem o número do processo administrativo. Se o edital não trouxer código UASG, deixe nulo com confiança 0."),
    ("cidade_estado", "Cidade / Estado", "Local de prestação do serviço",
     "Formato Cidade/UF (ex.: São Paulo/SP). É o local de execução do serviço, que pode diferir da sede do órgão."),
    ("observacoes", "Observações", "Objeto da licitação — quantitativo de postos e unidades",
     "PADRÃO FIXO: somente o quantitativo operacional extraído do objeto, no formato '104 postos, 33 unidades (escolares e sede)'. Informe o nº de postos (de trabalho/serviço) e o nº de unidades, mantendo entre parênteses o tipo quando existir (escolares e sede, escolares, administrativas, unidades atendidas...). NÃO escreva vistoria, garantia, descrição do objeto nem outras observações — isso vai para as flags/comentário. Se o edital não trouxer postos/unidades explícitos, deixe nulo."),
    ("valor_mensal", "Valor Mensal (R$)", "Valor estimado mensal",
     "Número (sem cifrão). Traga apenas se o edital informar valor mensal/preço mensal estimado explícito. Se houver apenas valor global e vigência, deixe nulo (a validação confere a conta, sem dividir por conta própria)."),
    ("meses", "Meses", "Prazo de vigência do contrato",
     "Número inteiro de meses da vigência inicial. Se houver prorrogações previstas além dela, use apenas a vigência inicial."),
    ("valor_global", "Valor Global (R$)", "Valor estimado total",
     "Número (sem cifrão). Valor total estimado da contratação durante a vigência."),
    ("tipo_disputa", "Tipo de Disputa", "Modo de disputa da sessão",
     "Somente: Aberto, Fechado, Aberto e fechado, Fechado e aberto. Use a ordem quando o edital indicar sequência."),
]

FIELD_KEYS = [f[0] for f in FIELD_SPECS]
LABELS = {f[0]: f[1] for f in FIELD_SPECS}
REQUIRED_FIELDS = ["data", "horario", "num_pregao", "orgao", "servicos"]
ALLOWED_SERVICOS = [
    "Ar Condicionado", "Cadeado/Fechadura", "Playground", "Academia",
    "Portaria", "Vigilância", "Recepção",
]  # rótulos usados na planilha real
ALLOWED_DISPUTA = ["Aberto", "Fechado", "Aberto e fechado", "Fechado e aberto"]
KNOWN_SITES = ["Compras.gov.br", "BLL", "Licitanet", "Portal de Compras Públicas", "BNC", "Licitações-e"]

# (chave da flag, texto que vai para a coluna Observações)
OBS_CHECKLIST = [
    ("vistoria_obrigatoria", "Vistoria obrigatória"),
    ("garantia_exigida", "Garantia exigida"),
    ("exclusividade_me_epp", "Exclusividade ME/EPP"),
    ("orcamento_sigiloso", "Orçamento sigiloso"),
]


def normalize_header(header: str) -> str:
    h = unicodedata.normalize("NFKD", str(header or ""))
    h = "".join(c for c in h if not unicodedata.combining(c))
    h = h.lower().replace("º", "o").replace("ª", "a")
    h = re.sub(r"[^a-z0-9]+", " ", h).strip()
    return re.sub(r"\s+", " ", h)


HEADER_ALIASES = {
    "data": "data",
    "horario": "horario",
    "hora da sessao": "horario",
    "n do pregao": "num_pregao",
    "no do pregao": "num_pregao",
    "numero do pregao": "num_pregao",
    "pregao": "num_pregao",
    "n pregao": "num_pregao",
    "site": "site",
    "plataforma": "site",
    "servicos": "servicos",
    "servico": "servicos",
    "objeto": "servicos",
    "orgao": "orgao",
    "entidade": "orgao",
    "cod e processo": "cod_processo",
    "codigo e processo": "cod_processo",
    "uasg e processo": "cod_processo",
    "cidade estado": "cidade_estado",
    "cidade uf": "cidade_estado",
    "observacoes": "observacoes",
    "obs": "observacoes",
    "valor mensal rs": "valor_mensal",
    "valor mensal r": "valor_mensal",
    "valor mensal": "valor_mensal",
    "meses": "meses",
    "valor global rs": "valor_global",
    "valor global r": "valor_global",
    "valor global": "valor_global",
    "valor total rs": "valor_global",
    "valor total r": "valor_global",
    "tipo de disputa": "tipo_disputa",
    "modo de disputa": "tipo_disputa",
}


def canonical_for_header(header: str):
    return HEADER_ALIASES.get(normalize_header(header))


# Colunas da aba preenchidas manualmente pelo operador (não vêm do edital):
# ficam em branco no lançamento e NÃO geram alerta de "sem mapeamento".
IGNORED_HEADERS = {"empresa", "situacao", "legenda"}
