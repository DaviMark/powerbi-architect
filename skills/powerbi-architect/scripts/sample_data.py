#!/usr/bin/env python3
"""sample_data.py — realistic sample values for previews (part of the powerbi-architect skill).

Python 3.9+ standard library only. Offline. Used by preview_pbir.py and report.py; it never touches data.

A preview is only as honest as its numbers: "9", "7.5" or grey bars hide what Power BI will show (long
labels, "R$ 18,6 mi", percentages that cross the target). This module

  * formats a number with the measure's own format string, the way Power BI shows it in pt-BR
    (`fmt(0.914, "0.0%")` → "91,4%", `fmt(3.1e6, "\\R\\$ #,0", compact=True)` → "R$ 3,1 mi");
  * invents plausible members for a column from its name (Região → Sudeste, Sul…; Transportadora →
    ten carrier names; Cliente → fifteen companies), with realistic counts;
  * invents values for a measure from its name and format (a percentage near 90% for "% No Prazo",
    a few percent for "% Devolução", millions for "Custo Frete"), its target ("Meta …") a little above
    or below, and per-category values that add up (totals) or spread around the total (ratios).

Everything is deterministic: the same model gives the same sample, so critiques are reproducible.

    python sample_data.py <Name>.SemanticModel/definition [--fields "dm_x[Col]" ...]   # prints a sample
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sys
import unicodedata

GOOD, BAD, NEUTRAL = "#00824D", "#CE2C31", "#3E63DD"

# Members by column-name keyword (accent-free, lower case). Order matters: first match wins.
MEMBERS = [
    (("regiao", "regional"), ["Sudeste", "Sul", "Nordeste", "Centro-Oeste", "Norte"]),
    (("uf", "estado"), ["SP", "RJ", "MG", "RS", "PR", "SC", "BA", "PE", "GO", "PA", "CE", "AM"]),
    (("cidade", "municipio"), ["São Paulo", "Rio de Janeiro", "Belo Horizonte", "Porto Alegre", "Curitiba",
                               "Salvador", "Recife", "Goiânia", "Belém", "Fortaleza", "Campinas", "Manaus"]),
    (("transportadora",), ["Rápida Sul", "TransNorte", "Via Leste", "LogMais", "Cargas Centro",
                           "Expresso Litoral", "Rota Oeste", "Trans Serra", "Translog Vale", "Fretes Planalto"]),
    (("fornecedor",), ["Metalúrgica Aurora", "Embalagens Delta", "Química Boa Vista", "Plásticos Vale Azul",
                       "Têxtil Horizonte", "Papelaria Central", "Eletro Sul Componentes", "Agro Campo Verde",
                       "Madeireira Serra", "Distribuidora Atlântico", "Ferragens Monte Alto", "Vidros Cristal"]),
    (("conta contabil", "conta"), ["Receita de Vendas", "Custo das Mercadorias", "Despesas com Pessoal",
                                   "Marketing", "Aluguel", "Tecnologia", "Logística", "Impostos",
                                   "Serviços de Terceiros", "Manutenção", "Viagens"]),
    (("centro de custo", "centro"), ["Comercial", "Operações", "Administrativo", "Tecnologia", "Logística",
                                     "Marketing", "Pessoas"]),
    (("cliente", "empresa"), ["Mercado Horizonte", "Distribuidora Vale Azul", "Grupo Serra Alta",
                                       "Rede Bom Preço", "Comercial Rio Claro", "Atacadão Litoral",
                                       "Supermercados Aliança", "Indústria Pinhal", "Farmácias Vida Plena",
                                       "Construtora Alicerce", "Hotelaria Costa Azul", "Mercado Ponto Certo",
                                       "Lojas Estrela", "Super Econômico", "Padaria Trigo de Ouro"]),
    (("produto", "item", "sku"), ["Café Torrado 500g", "Açúcar Cristal 1kg", "Arroz Tipo 1 5kg",
                                  "Feijão Carioca 1kg", "Óleo de Soja 900ml", "Leite Integral 1L",
                                  "Macarrão Espaguete 500g", "Farinha de Trigo 1kg", "Sabão em Pó 1kg",
                                  "Detergente 500ml", "Papel Toalha 2un", "Água Mineral 1,5L"]),
    (("categoria", "familia", "grupo", "linha"), ["Alimentos", "Bebidas", "Limpeza", "Higiene", "Bazar",
                                                  "Hortifrúti"]),
    (("segmento",), ["Varejo", "Atacado", "Indústria", "Serviços"]),
    (("canal",), ["Loja física", "E-commerce", "Televendas", "Marketplace"]),
    (("modal",), ["Rodoviário", "Aéreo", "Ferroviário", "Cabotagem"]),
    (("status", "situacao"), ["Concluído", "Em andamento", "Atrasado", "Cancelado"]),
    (("prioridade",), ["Alta", "Média", "Baixa"]),
    (("equipe", "time", "squad"), ["Suporte N1 Sul", "Suporte N1 Norte", "Suporte N2", "Especialistas",
                                   "Atendimento VIP"]),
    (("vendedor", "consultor", "atendente", "analista", "funcionario", "colaborador", "responsavel"),
     ["Ana Souza", "Bruno Lima", "Carla Mendes", "Diego Rocha", "Elisa Prado", "Fábio Nunes", "Gabriela Reis",
      "Henrique Alves", "Isabela Costa", "João Martins"]),
    (("departamento", "area", "setor", "diretoria", "unidade", "filial", "loja"),
     ["Comercial", "Operações", "Financeiro", "Tecnologia", "Pessoas", "Marketing"]),
    (("cargo", "funcao"), ["Analista", "Coordenador", "Gerente", "Assistente", "Especialista"]),
    (("genero", "sexo"), ["Feminino", "Masculino"]),
    (("faixa",), ["Até 30 dias", "31 a 60 dias", "61 a 90 dias", "Acima de 90 dias"]),
    (("tipo",), ["Tipo A", "Tipo B", "Tipo C"]),
]
MONTHS = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
# Measures that are better when they go down (accent-free, lower case).
DOWN_IS_GOOD = ("atraso", "custo", "despesa", "devoluc", "devolv", "reabert", "cancel", "churn", "perda",
                "inadimpl", "vencid", "tempo", "lead time", "prazo medio", "turnover", "rotatividade",
                "absenteismo", "falta", "ruptura", "reclamac", "erro", "defeito", "frete", "desconto",
                "glosa", "multa", "ociosidade", "estoque parado", "dias em atraso", "sem giro", "obsolet",
                "parado", "avaria")


def plain(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c))


def h(*parts) -> float:
    """Deterministic number in [0, 1) from any key."""
    return int(hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def down_is_good(name: str) -> bool:
    n = plain(name)
    if "no prazo" in n or "dentro" in n or "sla" in n:
        return False
    return any(w in n for w in DOWN_IS_GOOD)


# ---------------------------------------------------------------------- formatting (pt-BR)
def _group(digits: str) -> str:
    out = []
    while len(digits) > 3:
        out.insert(0, digits[-3:])
        digits = digits[:-3]
    return ".".join([digits] + out)


def kind_of(fmt: str | None, name: str = "") -> str:
    f = fmt or ""
    if "%" in f:
        return "pct"
    if "R$" in f.replace("\\", "") or "$" in f:
        return "money"
    if re.search(r"0\.0", f):
        return "decimal"
    if f:
        return "count"
    n = plain(name)
    if n.startswith("%") or "percent" in n or "taxa" in n:
        return "pct"
    return "count"


def fmt(v: float | None, fmt_string: str | None, compact: bool = False, name: str = "") -> str:
    """A number as Power BI shows it with this format string in pt-BR. compact → display units (mil, mi, bi),
    as data labels and cards use them."""
    if v is None:
        return ""
    f = (fmt_string or "").split(";")[0] if not (fmt_string or "").startswith("+") else (fmt_string or "")
    plus = f.startswith("+")
    f = f.lstrip("+").split(";")[0]
    k = kind_of(f, name)
    m = re.search(r"\.(0+)", f)
    dec = len(m.group(1)) if m else 0
    prefix = "R$ " if k == "money" else ""
    x = v * 100 if k == "pct" else v
    unit = ""
    if compact and k in ("money", "count", "decimal") and abs(x) >= 1000:
        for limit, name_ in ((1e9, " bi"), (1e6, " mi"), (1e3, " mil")):
            if abs(x) >= limit:
                x, unit = x / limit, name_
                break
        dec = 1 if abs(x) < 100 else 0
    sign = "-" if x < 0 else ("+" if plus and x > 0 else "")
    s = f"{abs(x):.{dec}f}"
    ip, _, dp = s.partition(".")
    body = _group(ip) + ("," + dp if dp else "")
    return f"{sign}{prefix}{body}{unit}{'%' if k == 'pct' else ''}"


# ---------------------------------------------------------------------- members
def members(field: str, n: int | None = None) -> list[str]:
    """Plausible members of a column, from its name: 'dm_cidade[Região]' → five regions."""
    col = field.split("[")[-1].rstrip("]")
    c = plain(col)
    if c in ("ano-mes", "ano mes", "mes/ano", "mes-ano", "periodo", "competencia", "mes ano"):
        today = dt.date.today()
        out = []
        for i in range(11, -1, -1):
            y, m = today.year, today.month - i
            while m <= 0:
                y, m = y - 1, m + 12
            out.append(f"{MONTHS[m - 1]}/{str(y)[2:]}")
        return out[: n or 12]
    if c in ("mes", "mes nome", "nome mes"):
        return MONTHS[: n or 12]
    if c == "ano":
        y = dt.date.today().year
        return [str(y - 1), str(y)][: n or 2]
    if c in ("trimestre", "quarter"):
        return ["T1", "T2", "T3", "T4"]
    if c in ("dia da semana", "dia semana"):
        return ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
    for words, vals in MEMBERS:
        if any(re.search(rf"(^|[^a-z]){w}", c) for w in words):
            return vals[: n or len(vals)]
    k = 8 if n is None else n
    return [f"{col} {chr(65 + i)}" for i in range(k)]


# ---------------------------------------------------------------------- values
class Synth:
    """Values for every measure of a model, consistent across cards, charts and tables."""

    def __init__(self, formats: dict[str, str] | None = None, expressions: dict[str, str] | None = None):
        self.formats = formats or {}
        self.rel = relations(expressions or {})
        self.const = {}
        for k, e in (expressions or {}).items():          # targets are often constants: Meta % Vencido = 0.15
            try:
                self.const[k] = float(" ".join((e or "").split()))
            except ValueError:
                pass
        self._tot: dict[str, float] = {}
        # % = part / whole: the part is sized so the percentage lands where its name says (no prazo ≈ 90%,
        # devolução ≈ 2%), instead of a random slice.
        self.share: dict[str, float] = {}
        for m, rel in self.rel.items():
            if rel[0] == "ratio" and self.rel.get(rel[1], ("",))[0] == "part" and self.kind(m) == "pct":
                self.share[rel[1]] = min(max(self.guess(m), 0.001), 0.999)
        # In [A] - [B], B is a slice of A: cost of revenue, a budget close to the actual.
        self.anchor: dict[str, tuple[str, float]] = {}
        for m, rel in self.rel.items():
            if rel[0] == "diff" and rel[2] not in self.rel and rel[2] not in self.const:
                b = plain(rel[2])
                close = any(w in b for w in ("orcad", "meta", "previst", "referencia", "aa", "anterior", "plano"))
                self.anchor[rel[2]] = (rel[1], (0.92 + 0.12 * h("anchor", rel[2])) if close
                                       else (0.55 + 0.25 * h("anchor", rel[2])))

    def kind(self, m: str) -> str:
        return kind_of(self.formats.get(m), m)

    def total(self, m: str) -> float:
        if m not in self._tot:
            self._tot[m] = self._total(m)
        return self._tot[m]

    def _total(self, m: str) -> float:
        if m in self.const:
            return self.const[m]
        if m in self.anchor:
            a, f = self.anchor[m]
            return self.total(a) * f
        rel = self.rel.get(m)
        if rel and rel[0] == "alias":
            return self.total(rel[1])
        if rel and rel[0] == "prior":
            return self.total(rel[1]) * (0.86 + 0.18 * h("prior", m))
        if rel and rel[0] == "part":       # CALCULATE ( [Parent], filter ): a share of it, the same for the same filter
            share = self.share.get(m, 0.12 + 0.3 * h("part", rel[2] if len(rel) > 2 else m))
            return self.total(rel[1]) * share
        if rel and rel[0] in ("ratio", "growth"):         # consistent with A and B, when it is plausible
            a, b = self.total(rel[1]), self.total(rel[2])
            v = (a / b if rel[0] == "ratio" else (a - b) / b) if b else 0.0
            if self.plausible(m, v):
                return v
            self.rel.pop(m)                               # implausible (e.g. EBITDA over a slice of revenue)
        if rel and rel[0] == "diff":
            return max(self.total(rel[1]) - self.total(rel[2]), 0.0)
        return self.guess(m)

    def plausible(self, m: str, v: float) -> bool:
        n, k = plain(m), self.kind(m)
        if k == "pct":
            return (-0.5 < v < 0.5) if any(w in n for w in ("var", "desvio", "cresc", "economia")) else 0 <= v <= 1.0
        if k in ("decimal", "count") and any(w in n for w in ("dias", "cobertura", "prazo", "tempo")):
            return 0.3 <= v <= 400
        return v >= 0

    def guess(self, m: str) -> float:
        n, k, r = plain(m), self.kind(m), h("total", m)
        if n.startswith("meta "):
            base = self.total(m[5:])
            if self.kind(m[5:]) == "pct":
                up = not down_is_good(m[5:])
                t = base + (0.035 if up else -0.01) + 0.02 * r
                return round(t / 0.05) * 0.05 if up else max(round(t * 100) / 100, 0.01)
            return base * (1.05 if not down_is_good(m[5:]) else 0.95)
        if k == "pct":
            if down_is_good(m) or any(w in n for w in ("devol", "reabert", "cancel")):
                return 0.012 + 0.06 * r
            if "margem" in n:
                return 0.24 + 0.1 * r
            if any(w in n for w in ("var", "cresc", "desvio")):
                return -0.04 + 0.12 * r
            if "economia" in n:
                return 0.03 + 0.09 * r
            return 0.82 + 0.13 * r
        if k == "money":
            if any(w in n for w in ("medio", "media", "por ", "unit", "ticket", "preco")):
                return round(4 + 480 * r, 2)
            return round(1.2e6 + 2.4e7 * r, -3)
        if k == "decimal" or (k == "count" and re.search(r"\b(medio|media|dias|tempo|prazo|horas|idade|nota)\b", n)):
            if "csat" in n or "nota" in n or "satisf" in n:
                return 3.6 + 1.1 * r
            if "atraso" in n:
                return 1.5 + 9 * r
            if "cobertura" in n or "estoque" in n:
                return 12 + 40 * r
            if "dias" in n or "prazo" in n:
                return 3 + 25 * r
            return 1.5 + 9 * r
        if any(w in n for w in ("admiss", "deslig", "contrat", "demiss", "vaga", "afastad")):
            return round(8 + 110 * r)
        if any(w in n for w in ("cliente", "fornecedor", "funcionario", "colaborador", "headcount", "ativo")):
            return round(180 + 2400 * r)
        return round(4000 + 56000 * r)

    def additive(self, m: str) -> bool:
        n, k = plain(m), self.kind(m)
        return k in ("money", "count") and not any(w in n for w in ("medio", "media", "por ", "ticket", "preco",
                                                                    "unit", "meta "))

    def by(self, m: str, labels: list[str], field: str = "") -> list[float]:
        """Values of m for each member of a field: shares of the total for sums, spread around it for ratios.
        Time fields get a gentle trend instead of a ranking."""
        if not labels:
            return []
        tot, n = self.total(m), len(labels)
        is_time = plain(field.split("[")[-1].rstrip("]")) in ("ano-mes", "mes", "ano", "periodo", "trimestre",
                                                             "ano mes", "competencia")
        if plain(m).startswith("meta "):
            return [tot] * n
        self.total(m)                                     # settles which relations hold
        if m in self.anchor:
            a, f = self.anchor[m]
            return [v * f * (0.94 + 0.12 * h(m, field, lab)) for v, lab in zip(self.by(a, labels, field), labels)]
        rel = self.rel.get(m)
        if rel and rel[0] == "alias":
            return self.by(rel[1], labels, field)
        if rel and rel[0] == "prior":
            f = self.total(m) / (self.total(rel[1]) or 1)
            return [v * f * (0.95 + 0.1 * h(m, field, lab)) for v, lab in zip(self.by(rel[1], labels, field), labels)]
        if rel and rel[0] in ("ratio", "growth"):         # each member's own A / B
            a, b = self.by(rel[1], labels, field), self.by(rel[2], labels, field)
            out = [((x / y) if rel[0] == "ratio" else (x - y) / y) if y else 0.0 for x, y in zip(a, b)]
            if self.kind(m) == "pct" and rel[0] == "ratio":
                out = [min(max(v, 0.001), 0.999) for v in out]
            return out
        if rel and rel[0] == "part":
            parent = self.by(rel[1], labels, field)
            share = self.total(m) / (self.total(rel[1]) or 1)
            key = rel[2] if len(rel) > 2 else m
            spread = min(0.25, (1 - share) * 0.9)            # a share near 100% can only move a little
            return [v * share * (1 - spread + 2 * spread * h(key, field, lab)) for v, lab in zip(parent, labels)]
        if rel and rel[0] == "diff":
            a, b = self.by(rel[1], labels, field), self.by(rel[2], labels, field)
            return [max(x - y, 0.0) for x, y in zip(a, b)]
        out = []
        for i, lab in enumerate(labels):
            r = h(m, field, lab)
            if is_time:
                drift = (i - n / 2) / n * 0.12 * (1 if h("trend", m) > 0.35 else -1)
                noise = (r - 0.5) * 0.05
                f = 1 + drift + noise
                v = tot / n * f if self.additive(m) else tot * f
            elif self.additive(m):
                w = (0.55 ** (i * 0.55)) * (0.75 + 0.5 * r)     # a realistic long tail
                v = w
            else:
                spread = min(0.06, tot * 0.45) if self.kind(m) == "pct" else 0.25
                v = tot * (1 + (r - 0.5) * 2 * spread) if self.kind(m) != "pct" else tot + (r - 0.5) * 2 * spread
            out.append(v)
        if self.additive(m) and not is_time:
            s = sum(out) or 1
            out = [v / s * tot for v in out]
        if self.kind(m) == "pct" and not any(w in plain(m) for w in ("var", "desvio", "cresc")):
            out = [min(max(v, 0.001), 0.999) for v in out]
        return out

    def label(self, m: str, v: float) -> str:
        return fmt(v, self.formats.get(m), compact=True, name=m)


def _split_args(inner: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in inner:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return out + [cur.strip()] if cur.strip() else out


def _first_ref(x: str) -> str | None:
    m = re.search(r"(?<![\w'\]])\[([^\]]+)\]", x)
    return m.group(1) if m else None


def relations(expressions: dict[str, str]) -> dict[str, tuple]:
    """How measures derive from each other, read from their DAX, so a sample keeps 'vencido ≤ aberto',
    'custo < receita' and '% = A / B' true on every card and bar:
      ("alias", A)        [A]
      ("prior", A)        CALCULATE ( [A], SAMEPERIODLASTYEAR | DATEADD | PARALLELPERIOD … )
      ("part", A)         CALCULATE ( [A], filter ) or - CALCULATE ( … )
      ("diff", A, B)      [A] - [B]
      ("ratio", A, B)     DIVIDE ( [A], [B] | ABS ( [B] ) | CALCULATE ( [B], … ) )
      ("growth", A, B)    DIVIDE ( [A] - [B], [B] )"""
    out = {}
    names = set(expressions)
    for m, e in expressions.items():
        e1 = " ".join((e or "").split())
        if re.fullmatch(r"\[([^\]]+)\]", e1) and e1[1:-1] in names:
            out[m] = ("alias", e1[1:-1])
            continue
        r = re.match(r"^-? ?CALCULATE ?\( ?\[([^\]]+)\] ?,(.*)\)$", e1, re.I)
        if r and r.group(1) in names:
            prior = re.search(r"SAMEPERIODLASTYEAR|DATEADD|PARALLELPERIOD|PREVIOUSYEAR|PREVIOUSMONTH", r.group(2), re.I)
            out[m] = ("prior", r.group(1)) if prior else ("part", r.group(1), " ".join(r.group(2).split()))
            continue
        r = re.fullmatch(r"\[([^\]]+)\] ?- ?\[([^\]]+)\]", e1)
        if r and r.group(1) in names and r.group(2) in names:
            out[m] = ("diff", r.group(1), r.group(2))
            continue
        r = re.fullmatch(r"DIVIDE ?\((.*)\)", e1, re.I)
        if r:
            args = _split_args(r.group(1))
            if len(args) >= 2:
                num, den = args[0], _first_ref(args[1])
                g = re.fullmatch(r"\[([^\]]+)\] ?- ?\[([^\]]+)\]", num)
                if g and den == g.group(2) and g.group(1) in names and den in names:
                    out[m] = ("growth", g.group(1), den)
                elif re.fullmatch(r"\[([^\]]+)\]", num) and num[1:-1] in names and den in names and \
                        (re.fullmatch(r"(ABS ?\( ?)?\[[^\]]+\]( ?\))?", args[1], re.I) or
                         args[1].upper().startswith("CALCULATE")):
                    out[m] = ("ratio", num[1:-1], den)
    return out


def evaluate_text(expr: str, syn: "Synth") -> str | None:
    """The value of a simple text measure: string literals and FORMAT ( [Measure], "format" ) joined by &.
    None when the DAX is anything more (IF, VAR…): the caller then writes a plausible text itself."""
    parts = [p.strip() for p in re.split(r"&(?=(?:[^\"]*\"[^\"]*\")*[^\"]*$)", " ".join((expr or "").split()))]
    out = []
    for p in parts:
        lit = re.fullmatch(r'"((?:[^"]|"")*)"', p)
        if lit:
            out.append(lit.group(1).replace('""', '"'))
            continue
        f = re.fullmatch(r'FORMAT \( \[([^\]]+)\] ?, "([^"]*)" \)', p, re.I) or \
            re.fullmatch(r'FORMAT\(\[([^\]]+)\],\s*"([^"]*)"\)', p, re.I)
        if f:
            fs = f.group(2)
            out.append(fmt(syn.total(f.group(1)), fs if "R$" not in fs else "\\R\\$ " + fs.split("R$")[-1].strip()))
            continue
        return None
    return "".join(out) if out else None


def unit(text: str) -> float:
    """What a formatted value is divided by when written: 'R$ 3,1 mi' → 1e6, '91,4%' → 0.01, '48.210' → 1.
    The preview reads series in the same units as the measure's formatted total."""
    t = text.strip()
    if t.endswith("%"):
        return 0.01
    for suffix, f in ((" bi", 1e9), (" mi", 1e6), (" mil", 1e3)):
        if t.endswith(suffix):
            return f
    return 1.0


def make_sample(formats: dict[str, str], fields: list[str], measures: list[str],
                helpers: dict[str, dict] | None = None, expressions: dict[str, str] | None = None,
                primary: dict[str, str] | None = None, progress: dict[str, str] | None = None,
                parameters: dict[str, str] | None = None) -> dict:
    """A preview sample (the format preview_pbir.py reads) whose numbers follow the model's formats, targets
    and DAX. primary: field → the measure a visual shows by that field (ring slices, the first column of a
    list, a trend's period); progress: field → the 0–1 measure of a list's progress bars; parameters: field
    parameter column → the field it shows first."""
    syn = Synth(formats, expressions)
    sample: dict = {"measures": {}, "colors": {}, "fields": {}, "series": {}, "values": {}, "progress": {},
                    "parameters": dict(parameters or {})}
    for f in fields:
        sample["fields"][f] = members(f)
    for f, real in (parameters or {}).items():
        sample["fields"].setdefault(real, members(real))
    for m in measures:
        tot = syn.total(m)
        text = syn.label(m, tot)
        sample["measures"][m] = text
        u = unit(text)
        entry = {"total": tot}
        for f in sample["fields"]:
            vals = syn.by(m, sample["fields"][f], f)
            entry[f] = [round(x, 6) for x in vals]
            sample["series"][f"{m}@{f}"] = [round(x / u, 4) for x in vals]
        sample["values"][m] = entry
        month = next((f for f in sample["fields"] if plain(f.split("[")[-1]).startswith(("ano-mes", "mes"))), None)
        if month:
            sample["series"][m] = sample["series"][f"{m}@{month}"]
    for f, m in (primary or {}).items():
        real = (parameters or {}).get(f, f)
        if f"{m}@{real}" in sample["series"]:
            sample["series"][f] = sample["series"][f"{m}@{real}"]
            if real != f:
                sample["series"][real] = sample["series"][f"{m}@{real}"]
    for f, m in (progress or {}).items():
        if m in sample["values"] and f in sample["values"][m]:
            sample["progress"][f] = [round(min(max(x, 0.0), 1.0), 4) for x in sample["values"][m][f]]
    for name, spec in (helpers or {}).items():
        if "text" in spec:
            sample["measures"][name] = spec["text"]
        if "color" in spec:
            sample["colors"][name] = spec["color"]
    return sample


def model_formats(definition) -> dict[str, str]:
    """{measure: formatString} of a model's definition folder."""
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
    import audit_pbip
    model = audit_pbip.parse_model(definition)
    return {m.name: m.format_string for _, m in model.measures}


def main(argv: list[str] | None = None) -> int:
    import argparse
    from pathlib import Path
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("definition", type=Path, help="<Name>.SemanticModel/definition")
    ap.add_argument("--fields", nargs="*", default=[])
    a = ap.parse_args(argv)
    formats = model_formats(a.definition)
    print(json.dumps(make_sample(formats, a.fields, list(formats)), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
