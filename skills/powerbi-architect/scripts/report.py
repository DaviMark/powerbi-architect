#!/usr/bin/env python3
"""report.py — a finished, critiqued Power BI report from a semantic model, in one command
(part of the powerbi-architect skill).

Python 3.9+ standard library only. Offline. Writes only inside the project folder it is given.

    python report.py <project folder> [--pedido "what the user asked"] [--restyle] [--check]

The project folder holds <Name>.SemanticModel (TMDL) and <Name>.Report (PBIR, empty or not). The script

  1. reads the model: facts, dimensions, the date table, every measure with its format, its target
     ("Meta …") and the text, colour and title measures that already describe it;
  2. writes the measures a professional page needs and the model lacks, in the house DAX patterns, each
     with a description and a display folder: KPI context lines (distance to the target, or the change
     against last year), their good/bad colours, bar colours that turn red off target, conclusion titles,
     and the _Documentacao table;
  3. designs the pages (new report) or improves the existing ones (--restyle: every field shown today
     stays on the page, pies become sorted bars, alt text and business labels are filled in);
  4. builds them with pbir_layout.py (theme, shell, grid, phone layout, layout lock: hand edits survive),
     writes a realistic preview sample, renders the pages, and fixes what the pixel critique finds
     (rows that do not fit, cut labels) until it is clean; then runs the audit;
  5. prints a short summary: pages, measures added, critique, audit, files.

--pedido picks the pages: "visão geral" and the entity to compare ("comparando as transportadoras").
Without it: an overview, a page for the main entity and the documentation page.
Re-run it after editing the model: hand edits to the pages are kept (three-way merge).
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import audit_pbip  # noqa: E402
import new_project  # noqa: E402
import pbir_layout  # noqa: E402
import sample_data as sd  # noqa: E402
from sample_data import BAD, GOOD, plain  # noqa: E402

THEME = HERE.parent / "templates" / "theme" / "powerbi-architect-acessivel.json"
ACCENT = "#18181B"
INK = "#18181B"
ACRONYMS = {"uf", "sla", "csat", "nps", "kpi", "cmv", "ebitda", "dre", "rh", "ti", "sku", "otd", "otif", "roi"}
REGION_WORDS = ("regiao", "regional", "categoria", "segmento", "canal", "modal", "area", "departamento",
                "unidade", "filial", "linha", "familia", "tipo", "prioridade", "equipe")
ENTITY_WORDS = ("cliente", "fornecedor", "transportadora", "produto", "vendedor", "equipe", "funcionario",
                "colaborador", "loja", "filial", "projeto", "conta", "parceiro", "medico", "aluno", "curso")


def label(name: str) -> str:
    """Business label in sentence case: '% No Prazo' → '% no prazo', 'Custo Frete' → 'Custo frete'."""
    words = name.split(" ")
    out = []
    for i, w in enumerate(words):
        lw = w.lower()
        if plain(lw.strip("()")) in ACRONYMS:
            out.append(w.upper())
        elif i == 0 or (i == 1 and words[0] in ("%", "#")):
            out.append(w[:1].upper() + w[1:].lower() if i == 0 else lw)
        else:
            out.append(lw)
    return " ".join(out)


FEMININE = ("equipe", "unidade", "filial", "loja", "conta", "categoria", "regiao", "cidade", "empresa", "area",
            "marca", "linha", "familia", "transportadora", "campanha", "escola", "turma", "obra")


def article(plural_noun: str) -> str:
    """'As' for transportadoras, equipes, lojas; 'Os' for clientes, fornecedores, produtos."""
    p = plain(plural_noun)
    return "As" if p.endswith("as") or any(p.startswith(w) for w in FEMININE) or p.endswith(("coes", "dades")) else "Os"


def plural_of(noun: str) -> str:
    """'Transportadora' → 'Transportadoras', 'Fornecedor' → 'Fornecedores', 'Centro de Custo' → 'Centros de custo'."""
    head, sep, tail = noun.partition(" de ")
    w = head.split(" ")[0]
    rest = head[len(w):]
    if w.endswith("s"):
        many = w
    elif w.endswith(("r", "z")):
        many = w + "es"
    elif w.endswith("ão"):
        many = w[:-2] + "ões"
    elif w.endswith("l"):
        many = w[:-1] + "is"
    else:
        many = w + "s"
    return many + rest + (sep + tail.lower() if sep else "")


def col_of(field: str) -> str:
    return field.split("[")[-1].rstrip("]")


def refs(expr: str) -> set[str]:
    """Measures referenced as [Name] (not Table[Column])."""
    return {m.group(1) for m in re.finditer(r"(?<![\w'\]])\[([^\]]+)\]", expr or "")}


def dax_fmt(fmt: str) -> str:
    return (fmt or "#,0").replace("\\", "").split(";")[0]


# ---------------------------------------------------------------------- the model
class Model:
    def __init__(self, project: Path):
        sm = sorted(project.glob("*.SemanticModel"))
        if not sm:
            sys.exit(f"report.py: no *.SemanticModel folder in {project}")
        self.sm = sm[0]
        self.name = self.sm.name[: -len(".SemanticModel")]
        self.definition = self.sm / "definition"
        self.m = audit_pbip.parse_model(self.definition)
        self.measures = {x.name: x for _, x in self.m.measures}
        self.home = {x.name: t.name for t, x in self.m.measures}
        counts: dict[str, int] = {}
        for t, _ in self.m.measures:
            counts[t.name] = counts.get(t.name, 0) + 1
        self.mtable = max(counts, key=counts.get) if counts else "_Medidas"
        self.date = next((t for t in self.m.tables if t.data_category == "Time"), None) or \
            next((t for t in self.m.tables if "calend" in plain(t.name)), None)
        self.date_col = next((c.name for c in (self.date.columns if self.date else [])
                              if c.data_type == "dateTime" and (c.is_key or plain(c.name) == "data")), None)
        self.formats = {k: v.format_string for k, v in self.measures.items()}
        self.added: list[dict] = []

    # ---- classification
    def is_helper(self, n: str) -> bool:
        p = plain(n)
        return p.startswith(("texto", "cor ", "titulo", "rotulo", "meta ")) or \
            plain(self.measures[n].display_folder) in ("textos", "cores", "titulos", "metas", "rotulos") \
            if n in self.measures else p.startswith(("texto", "cor ", "titulo", "meta "))

    def kind(self, n: str) -> str:
        return sd.kind_of(self.formats.get(n), n)

    def target_of(self, n: str) -> str | None:
        """The target of a measure: 'Meta <n>', or a 'Meta …' of the same kind (a percentage for a
        percentage) that an existing helper compares with n, or whose words are all in n's name."""
        if n not in self.measures or plain(n).startswith("meta "):
            return None
        same = [k for k in self.measures if plain(k).startswith("meta ") and
                (self.kind(k) == "pct") == (self.kind(n) == "pct")]
        exact = f"Meta {n}"
        if exact in self.measures:
            return exact
        for k, h in self.measures.items():               # a helper that compares n with a target
            if not self.is_helper(k) or plain(k).startswith("meta "):
                continue
            r = refs(h.expression)
            if n in r:
                for t in same:
                    if t in r:
                        return t
        words = set(re.findall(r"[\w%]+", plain(n)))
        for k in same:
            mw = set(re.findall(r"[\w%]+", plain(k[5:])))
            if mw and mw <= words and ("%" in mw) == ("%" in words):
                return k
        return None

    def helper(self, n: str, prefix: str, exclude: tuple[str, ...] = (), deep: bool = False) -> str | None:
        """An existing measure named `prefix…` whose DAX reads n first (or, deep, a non-ratio measure built on n:
        Texto A Vencer → [Valor a Vencer] → [Valor Aberto])."""
        cands = [k for k in self.measures if plain(k).startswith(prefix) and not plain(k).startswith(exclude)]
        for k in cands:
            r = refs(self.measures[k].expression)
            first = re.search(r"(?<![\w'\]])\[([^\]]+)\]", self.measures[k].expression or "")
            if n in r and (first and first.group(1) == n or not any(x in self.measures and not self.is_helper(x)
                                                                   and x != n for x in r)):
                return k
        if deep:
            for k in cands:
                for r in refs(self.measures[k].expression):
                    lead = re.search(r"(?<![\w'\]])\[([^\]]+)\]", self.measures[r].expression or "") \
                        if r in self.measures else None
                    if lead and lead.group(1) == n and not self.is_helper(r) and self.kind(r) != "pct":
                        return k
        return None

    def components(self) -> set[str]:
        """Counts used as the parts of a percentage: shown through the percentage, not as their own card."""
        out = set()
        for n, x in self.measures.items():
            if self.kind(n) == "pct" and "DIVIDE" in x.expression.upper():
                out |= {r for r in refs(x.expression) if r in self.measures and self.kind(r) == "count"}
        return out

    def kpis(self, k: int = 4) -> list[str]:
        cands = [n for n, x in self.measures.items() if not self.is_helper(n) and not x.is_hidden
                 and not re.search(r"\b(AA|PY|LY)\b|^var ", n, re.I)]
        if not cands:
            return []
        comp = self.components()
        score = {}
        for i, n in enumerate(cands):
            s = 0.0
            if self.target_of(n):
                s += 3
            if self.kind(n) == "pct":
                s += 2
            if self.kind(n) in ("money", "count"):
                s += 1
            if n in comp:
                s -= 3
            if sd.down_is_good(n) and self.kind(n) != "pct" and not self.target_of(n):
                s -= 0.5                                 # a cost alone is context; its share or target is the story
            if len(refs(self.measures[n].expression) & set(self.measures)) >= 2 and "DIVIDE" not in \
                    self.measures[n].expression.upper():
                s -= 1                                   # a difference of two others: context, not a headline
            score[n] = s - i * 0.01
        chosen = {cands[0]} | set(sorted(cands[1:], key=lambda n: -score[n])[: k - 1])
        return [n for n in cands if n in chosen]

    def main_kpi(self, kpis: list[str]) -> str:
        return max(kpis, key=lambda n: (bool(self.target_of(n)), self.kind(n) == "pct", -kpis.index(n)))

    def dims(self) -> list[tuple[str, str]]:
        """(table, label column) of every dimension: visible text columns of non-fact tables."""
        out = []
        for t in self.m.tables:
            if t is self.date or t.name.startswith("_") or plain(t.name).startswith(("ft_", "fato", "fact")):
                continue
            for c in t.columns:
                if c.data_type == "string" and not c.is_hidden and not c.is_key:
                    out.append((t.name, c.name))
        return out

    def entity(self, pedido: str) -> str | None:
        words = [plain(w) for w in re.findall(r"\w+", pedido or "")]
        stems = {w[:-2] if w.endswith("es") and len(w) > 5 else w[:-1] if w.endswith("s") else w for w in words}
        dims = self.dims()
        for t, c in dims:
            p = plain(c)
            if p in stems or p in words or any(s and (s == p or s.startswith(p)) for s in stems):
                return f"{t}[{c}]"
        for t, c in dims:
            if any(plain(c).startswith(w) for w in ENTITY_WORDS):
                return f"{t}[{c}]"
        return None

    def breakdown(self, avoid: str | None) -> str | None:
        avoid_t = avoid.split("[")[0] if avoid else None
        dims = [(t, c) for t, c in self.dims() if t != avoid_t]
        for w in REGION_WORDS:
            for t, c in dims:
                if plain(c).startswith(w):
                    return f"{t}[{c}]"
        return f"{dims[0][0]}[{dims[0][1]}]" if dims else None

    def month(self) -> str | None:
        if not self.date:
            return None
        cols = {plain(c.name): c.name for c in self.date.columns if not c.is_hidden}
        for k in ("ano-mes", "ano mes", "mes/ano", "periodo", "mes"):
            if k in cols:
                return f"{self.date.name}[{cols[k]}]"
        return None

    def year(self) -> str | None:
        if not self.date:
            return None
        c = next((c.name for c in self.date.columns if plain(c.name) == "ano"), None)
        return f"{self.date.name}[{c}]" if c else None

    def additive(self, n: str | None) -> bool:
        return bool(n) and sd.Synth(self.formats).additive(n) and self.kind(n) in ("money", "count")

    def parameter(self) -> str | None:
        """The field parameter's column (Mês · Trimestre · Ano tabs), when the model has one."""
        for t in self.m.tables:
            if plain(t.name).startswith(("_granularidade", "_periodo", "_parametro")) or                     any("NAMEOF" in (pt.source or "").upper() for pt in getattr(t, "partitions", [])):
                c = next((c.name for c in t.columns if not c.is_hidden), None)
                if c:
                    return f"{t.name}[{c}]"
        return None

    def app_name(self) -> str:
        n = re.sub(r"(?<=[a-zà-ú])(?=[A-Z])", " ", self.name.replace("_", " "))
        return n[:1].upper() + n[1:].lower() if " " in n else n

    def prior(self, n: str | None) -> str | None:
        """Last year's value of n: an existing 'n AA' style measure, or one written here."""
        if not n:
            return None
        for k, x in self.measures.items():
            e = " ".join((x.expression or "").split())
            if re.match(rf"^CALCULATE \( \[{re.escape(n)}\] ?, ?(SAMEPERIODLASTYEAR|DATEADD|PARALLELPERIOD)", e, re.I):
                return k
        if self.date is None or not self.date_col:
            return None
        d = f"'{self.date.name}'[{self.date_col}]" if " " in self.date.name else f"{self.date.name}[{self.date_col}]"
        return self.add(f"{n} AA", f"CALCULATE ( [{n}], SAMEPERIODLASTYEAR ( {d} ) )",
                        f"{label(n)} no mesmo período do ano anterior.", "Comparações", self.formats.get(n) or None)

    # ---- measures this report needs
    def add(self, name: str, expr: str, desc: str, folder: str, fmt: str | None = None) -> str:
        if name in self.measures:
            return name
        m = {"name": name, "expr": expr, "description": desc, "folder": folder}
        if fmt:
            m["format"] = fmt
        self.added.append(m)
        self.measures[name] = audit_pbip.Measure(name=name, expression=expr, display_folder=folder,
                                                 description=desc, format_string=fmt or "")
        self.formats[name] = fmt or ""
        self.home[name] = self.mtable
        return name

    def text_colour(self, n: str) -> str | None:
        """Font colour for a table column: red off target, ink otherwise."""
        t = self.target_of(n)
        if not t:
            return None
        existing = self.helper(n, "cor ", exclude=("cor var", "cor barra"))
        if existing:
            return existing
        up = not sd.down_is_good(n)
        off = f"[{n}] < [{t}]" if up else f"[{n}] > [{t}]"
        return self.add(f"Cor {n}", f"IF ( {off}, \"{BAD}\", \"{INK}\" )",
                        f"Cor de {label(n).lower()} em tabelas: vermelho fora da meta.", "Cores")

    def title(self, n: str) -> str | None:
        existing = self.helper(n, "titulo")
        if existing:
            return existing
        t = self.target_of(n)
        f = dax_fmt(self.formats.get(n))
        if t:
            expr = (f"\"{label(n)}: \" & FORMAT ( [{n}], \"{f}\" ) & IF ( [{n}] >= [{t}], \", acima\", \", abaixo\" ) & "
                    f"\" da meta de \" & FORMAT ( [{t}], \"{dax_fmt(self.formats.get(t))}\" )")
        else:
            expr = f"\"{label(n)} por mês: \" & FORMAT ( [{n}], \"{f}\" ) & \" no período\""
        return self.add(f"Titulo {n}", expr, f"Título do gráfico mensal de {label(n).lower()}, com a conclusão.",
                        "Títulos")

    def write(self) -> list[str]:
        """Append the added measures to the measures table's TMDL file (before its partitions)."""
        if not self.added:
            return []
        t = self.m.table(self.mtable)
        f = t.file if t else self.definition / "tables" / f"{self.mtable}.tmdl"
        text = f.read_text(encoding="utf-8")
        block = "".join("\n" + new_project.measure(m) for m in self.added)
        i = text.find("\n\tpartition ")
        text = text[:i].rstrip("\n") + "\n" + block + text[i:] if i >= 0 else text.rstrip("\n") + "\n" + block
        new_project.write_lf(f, text)
        if not any(x.name == "_Documentacao" for x in self.m.tables):
            new_project.write(self.definition / "tables" / "_Documentacao.tmdl", new_project.DOC_TABLES["_Documentacao"])
            model_tmdl = self.definition / "model.tmdl"
            if model_tmdl.exists():
                mt = model_tmdl.read_text(encoding="utf-8")
                if "ref table _Documentacao" not in mt and "ref table" in mt:
                    new_project.write_lf(model_tmdl, mt.rstrip("\n") + "\nref table _Documentacao\n")
        return [m["name"] for m in self.added]


# ---------------------------------------------------------------------- design
class Designer:
    """The house standard of a page, from the model (see the starter kits): KPI cards with trend and target,
    a trend with last year, a ring of the parts, lists to act on; an entity page; the documentation page."""

    def __init__(self, model: Model, pedido: str):
        self.md, self.pedido = model, pedido or ""
        self.kpis = model.kpis()
        self.main = model.main_kpi(self.kpis) if self.kpis else None
        self.entity = model.entity(self.pedido)
        self.split_dim = model.breakdown(self.entity)
        self.month = model.month()
        self.tabs = model.parameter()
        add = [k for k in self.kpis if model.additive(k)]
        self.volume = add[0] if add else (self.kpis[0] if self.kpis else None)
        self.rate = next((k for k in self.kpis if model.kind(k) == "pct" and           # a share, not a change
                          not re.search(r"var|desvio|cresc|economia", plain(k))), None)

    def kpi(self, n: str) -> dict:
        v = {"type": "kpiCard", "measure": n, "label": label(n),
             "alt": f"{label(n)} no último período, com a variação e a tendência"}
        if self.month:
            v["trend"] = self.month
        t = self.md.target_of(n)
        if t:
            v["reference"] = t
        if sd.down_is_good(n):
            v["higherIsBetter"] = False
        return v

    def bars(self, n: str, cat: str) -> dict:
        v = {"type": "clusteredBarChart", "category": cat, "values": [n], "sort": "desc",
             "title": f"{label(n)} por {label(col_of(cat)).lower()}",
             "alt": f"{label(n)} por {label(col_of(cat)).lower()}, do maior para o menor"}
        t = self.md.target_of(n)
        if t:
            v["target"] = t
            v["title"] += ": vermelho fora da meta"
            v["alt"] += "; em vermelho, fora da meta"
            if sd.down_is_good(n):
                v["higherIsBetter"] = False
        return v

    def trend(self, n: str) -> dict:
        v = {"type": "trend", "category": self.tabs or self.month, "values": [n], "seriesName": label(n),
             "title": f"{label(n)} por período" if self.tabs else f"{label(n)} por mês",
             "alt": f"{label(n)} por " + ("mês, trimestre ou ano" if self.tabs else "mês")}
        aa = self.md.prior(n)
        if aa:
            v["compare"] = aa
            v["compareName"] = "Ano anterior"
            v["alt"] += ", com o ano anterior"
        return v

    def ring(self, n: str, cat: str) -> dict:
        return {"type": "ring", "category": cat, "values": [n], "sort": "desc",
                "title": f"{label(n)} por {label(col_of(cat)).lower()}", "centerNote": label(n).lower(),
                "alt": f"{label(n)} dividido por {label(col_of(cat)).lower()}, com o total no centro"}

    def lst(self, item: str, top: int | None, values: list[str], avatars: bool = True) -> dict:
        tname = item.split("[")[0]
        detail = next((f"{t}[{c}]" for t, c in self.md.dims() if t == tname and f"{t}[{c}]" != item), None)
        vals = [x for x in values if x][:2]
        v = {"type": "list", "item": item, "values": vals, "sortBy": f"{vals[0]} desc",
             "title": (f"{article(self.plural(item))} {top} {self.plural(item).lower()} com mais {label(vals[0]).lower()}" if top
                       else f"{label(vals[0])} por {label(col_of(item)).lower()}"),
             "alt": f"{self.plural(item)} por {label(vals[0]).lower()}"}
        if top:
            v["top"] = top
        if detail and avatars:
            v["detail"] = detail
        if self.rate and self.rate not in vals:
            v["progress"] = self.rate
            v["alt"] += f", com {label(self.rate).lower()}"
        if not avatars:
            v["avatars"] = False
        return v

    def table(self, entity: str, measures: list[str]) -> dict:
        tname = entity.split("[")[0]
        extra = [f"{t}[{c}]" for t, c in self.md.dims() if t == tname and f"{t}[{c}]" != entity][:1]
        cols = [entity] + extra + measures[:6]
        v = {"type": "tableEx", "columns": cols, "sortBy": f"{measures[0]} desc",
             "title": f"{self.plural(entity)} comparadas por {label(measures[0]).lower()}",
             "alt": f"Tabela de {self.plural(entity).lower()} com {', '.join(label(x).lower() for x in measures[:6])}"}
        for m in measures:
            c = self.md.text_colour(m)
            if c:
                v["highlight"] = {"column": m, "colorMeasure": c}
                break
        return v

    def plural(self, field: str) -> str:
        c = col_of(field)
        w = next((w for w in re.findall(r"\w+", self.pedido) if plain(w).startswith(plain(c)) and len(w) > len(c)), None)
        return (w or plural_of(c)).capitalize()

    def pages(self) -> list[dict]:
        md, main = self.md, self.main
        if not main:
            sys.exit("report.py: the model has no measures to show")
        rows = [{"height": 104, "visuals": [self.kpi(k) for k in self.kpis]}]
        mid = []
        if self.month:
            mid.append(self.trend(self.volume))
        if self.split_dim:
            mid.append(self.ring(self.volume, self.split_dim) if md.additive(self.volume)
                       else self.bars(main, self.split_dim))
        if mid:
            rows.append({"height": 228, "split": [3, 2][: len(mid)], "visuals": mid})
        low = []
        if self.entity:
            low.append(self.lst(self.entity, 3, [self.volume, main if main != self.rate else None]))
        if self.split_dim:
            low.append(self.bars(main, self.split_dim) if md.target_of(main) else
                       self.lst(self.split_dim, None, [self.volume], avatars=False))
        if low:
            rows.append({"height": "fill", "visuals": low, **({"split": [3, 2]} if len(low) == 2 else {})})
        over = {"name": "Visão Geral", "icon": "layout-dashboard", "section": "Painéis", "rows": rows}
        if self.tabs:
            over["tabs"] = self.tabs
        pages = [over]
        if self.entity:
            others = [k for k in self.kpis if k != main]
            per = next((k for k in md.measures if not md.is_helper(k) and k not in self.kpis and
                        md.kind(k) in ("money", "decimal") and ("por " in plain(k) or "medio" in plain(k))), None)
            first_chart = main if md.target_of(main) else (self.volume or main)
            second = per or next((k for k in others if k != first_chart), None)
            top = [self.bars(first_chart, self.entity)] + ([self.bars(second, self.entity)] if second else [])
            measures = [main] + others + [k for k in md.measures if k not in self.kpis and not md.is_helper(k)
                                          and not md.measures[k].is_hidden and k not in md.components()
                                          and not re.search(r"\b(AA|PY|LY)\b", k)][:2]
            pages.append({"name": self.plural(self.entity), "icon": "list-details", "section": "Painéis", "rows": [
                {"height": 200, "visuals": top},           # the table below is 400 px: the full list scrolls
                {"height": "fill", "visuals": [self.table(self.entity, list(dict.fromkeys(measures)))]}]})
            over["action"] = {"text": f"Ver {self.plural(self.entity).lower()}", "page": self.plural(self.entity)}
        pages.append(self.doc_page())
        return pages

    def doc_page(self) -> dict:
        page = (json.loads(json.dumps(new_project.DOC_PAGE)) if any(t.name == "_Cargas" for t in self.md.m.tables)
                else {"name": "Documentação", "icon": "file-description", "slicers": [], "rows": [
                    {"height": 616, "visuals": [dict(new_project.DOC_PAGE["rows"][0]["visuals"][0])]}]})
        page["section"] = "Referência"
        return page

    def spec(self) -> dict:
        md = self.md
        s = {"app": md.app_name(), "measures": md.mtable, "slicers": [x for x in (self.split_dim,) if x],
             "pages": self.pages()}
        upd = next((k for k in md.measures if "atualiza" in plain(k)), None)
        if upd:
            s["updated"] = upd
        home = {k: v for k, v in md.home.items() if v != md.mtable}
        if home:
            s["measureHome"] = home
        return s


def keys(spec: dict) -> dict:
    """A stable key per visual (folder names derive from it), unique on its page."""
    for page in spec["pages"]:
        seen = set()
        for row in page.get("rows", []):
            for v in row.get("visuals", []):
                if v.get("key") or v.get("id"):
                    seen.add(v.get("key") or v.get("id"))
                    continue
                first = v.get("measure") or (v.get("values") or v.get("columns") or [""])[0] or ""
                base = "-".join(plain(str(x)) for x in (v.get("type"), first,
                                                         col_of(v.get("category") or v.get("item") or "")))
                k, i = re.sub(r"[^a-z0-9]+", "-", base).strip("-")[:48], 2
                while k in seen:
                    k = f"{k}-{i}"
                    i += 1
                v["key"] = k
                seen.add(k)
    return spec


def enhance(spec: dict, md: Model, designer: Designer) -> dict:
    """Bring an extracted (legacy) spec up to the standard without dropping any field: KPI cards with trend
    and target, bars red off target, conclusion titles, sorted tables with one highlight, alt text."""
    spec["measures"] = md.mtable
    upd = next((k for k in md.measures if "atualiza" in plain(k)), None)
    if upd:
        spec["updated"] = upd
    if not spec.get("app") or spec["app"] == md.name:
        spec["app"] = md.app_name()
    for page in spec["pages"]:
        for row in page.get("rows", []):
            for i, v in enumerate(row.get("visuals", [])):
                t = v.get("type")
                if t == "kpi":
                    card = designer.kpi(v["measure"])
                    if v.get("label") and v["label"] != v["measure"]:
                        card["label"] = v["label"]
                    for k in ("id", "key"):
                        if v.get(k):
                            card[k] = v[k]
                    row["visuals"][i] = v = card
                    row["height"] = max(row.get("height", 104) if isinstance(row.get("height"), int) else 104, 104)
                elif t in ("clusteredBarChart", "clusteredColumnChart"):
                    v["sort"] = "desc"
                    n = (v.get("values") or [None])[0]
                    tg = md.target_of(n) if n else None
                    if tg and not v.get("target") and not v.get("colorMeasure"):
                        v["target"] = tg
                        if sd.down_is_good(n):
                            v["higherIsBetter"] = False
                elif t == "lineChart" and len(v.get("values", [])) == 1:
                    n = v["values"][0]
                    tg = md.target_of(n)
                    if tg and not v.get("target"):
                        v["target"] = tg
                    if not v.get("titleMeasure"):
                        tm = md.title(n)
                        if tm:
                            v["titleMeasure"] = tm
                            v.pop("title", None)
                elif t == "tableEx":
                    ms = [c for c in v.get("columns", []) if "[" not in c]
                    if ms and not v.get("sortBy"):
                        v["sortBy"] = f"{ms[0]} desc"
                    if not v.get("highlight"):
                        for m in ms:
                            c = md.text_colour(m)
                            if c:
                                v["highlight"] = {"column": m, "colorMeasure": c}
                                break
                if v.get("title") and sum(w[:1].isupper() for w in v["title"].split()[1:]) >= 2:
                    v["title"] = label(v["title"])
                if not v.get("title") and not v.get("titleMeasure") and t not in ("kpi", "kpiCard", "slicer"):
                    vals = v.get("values") or [c for c in v.get("columns", []) if "[" not in c]
                    if vals and v.get("category"):
                        v["title"] = f"{label(vals[0])} por {label(col_of(v['category'])).lower()}"
                if t not in ("kpi", "kpiCard", "slicer") and (not v.get("alt") or v.get("alt") == t):
                    v["alt"] = v.get("title") or t
    if not any(plain(p["name"]).startswith("document") for p in spec["pages"]):
        spec["pages"].append(designer.doc_page())
    if spec["pages"] and spec["pages"][0]["name"].lower().startswith(("página", "pagina", "page")):
        spec["pages"][0]["name"] = "Visão Geral"
    for p in spec["pages"]:
        p.setdefault("icon", "file-description" if plain(p["name"]).startswith("document") else "layout-dashboard")
        p.setdefault("section", "Referência" if plain(p["name"]).startswith("document") else "Painéis")
    if designer.tabs and spec["pages"]:
        spec["pages"][0].setdefault("tabs", designer.tabs)
    for p in spec["pages"]:                              # taller KPI cards: the tallest row gives the pixels back
        rows = p.get("rows", [])
        fixed = [r for r in rows if isinstance(r.get("height"), int)]
        used = sum(r["height"] for r in fixed) + 16 * max(len(rows) - 1, 0)
        if used > 616 and fixed and all(isinstance(r.get("height"), int) for r in rows):
            tall = max((r for r in fixed if not any(v.get("type") == "kpiCard" for v in r["visuals"])),
                       key=lambda r: r["height"], default=None)
            if tall:
                tall["height"] -= -(-(used - 616) // 4) * 4
    return spec


# ---------------------------------------------------------------------- the sample the preview reads
def fields_of(spec: dict) -> tuple[list[str], list[str], dict, dict]:
    """Fields and measures a spec shows, the measure each field is shown with first, and list progress."""
    fields, measures, primary, progress = [], [], {}, {}
    for page in spec["pages"]:
        for f in [page.get("tabs")] if page.get("tabs") else []:
            fields.append(f)
        for row in page.get("rows", []):
            for v in row.get("visuals", []):
                for k, x in v.items():
                    for item in (x if isinstance(x, list) else [x]):
                        if not isinstance(item, str):
                            continue
                        if k in ("category", "columns", "rows", "field", "details", "item", "detail", "status",
                                 "trend") and "[" in item:
                            fields.append(item)
                        elif k in ("measure", "values", "columns", "lineValues", "target", "x", "y", "size",
                                   "reference", "compare", "progress") and "[" not in item:
                            measures.append(item)
                anchor = v.get("item") or v.get("category")
                first = (v.get("values") or [v.get("measure")])[0]
                if anchor and first and anchor not in primary:
                    primary[anchor] = first
                if v.get("type") == "list" and v.get("progress"):
                    progress[v["item"]] = v["progress"]
    fields += spec.get("slicers", [])
    return list(dict.fromkeys(fields)), list(dict.fromkeys(measures)), primary, progress


def make_sample(spec: dict, md: Model) -> dict:
    fields, measures, primary, progress = fields_of(spec)
    return sample_for(md, fields, measures, primary, progress)


def sample_for_report(project: Path) -> dict:
    """A realistic preview sample for any PBIR report in a project (whoever built it): the fields and
    measures its visuals use, with values that follow the model's formats, targets and DAX."""
    md = Model(project)
    used: set = set()
    for rep in project.glob("*.Report"):
        used |= _visual_fields(rep)
    fields = sorted(f"{e}[{p}]" for e, p in used if p not in md.measures)
    measures = sorted(p for _, p in used if p in md.measures)
    return sample_for(md, fields, measures, {}, {})


def sample_for(md: Model, fields: list[str], measures: list[str], primary: dict, progress: dict) -> dict:
    expressions = {k: v.expression for k, v in md.measures.items()}
    syn = sd.Synth(md.formats, expressions)
    params = {}
    tabs = md.parameter()
    if tabs and md.month():
        params[tabs] = md.month()
    shown = [m for m in measures if not md.is_helper(m) or plain(m).startswith("meta ")]
    for m in list(shown):
        t = md.target_of(m)
        if t and t not in shown:
            shown.append(t)
    sample = sd.make_sample(md.formats, [f for f in fields if f != tabs], shown, expressions=expressions,
                            primary=primary, progress=progress, parameters=params)
    for n, x in md.measures.items():
        p = plain(n)
        if p.startswith(("texto", "titulo")):
            txt = sd.evaluate_text(x.expression, syn)
            if txt is None and "atualiza" in p:
                import datetime as dt
                txt = f"Atualizado em {dt.date.today():%d/%m/%Y} 08:00"
            if txt is None:
                first = re.search(r"(?<![\w'\]])\[([^\]]+)\]", x.expression or "")
                base = first.group(1) if first and first.group(1) in md.measures else None
                t = md.target_of(base) if base else None
                if base and t:
                    tot, tv = syn.total(base), syn.total(t)
                    txt = (f"{label(base)}: {sd.fmt(tot, md.formats.get(base))}, "
                           f"{'acima' if tot >= tv else 'abaixo'} da meta de {sd.fmt(tv, md.formats.get(t))}")
                elif base:
                    txt = f"{label(base)}: {sd.fmt(syn.total(base), md.formats.get(base), compact=True)}"
            if txt is not None:
                sample["measures"][n] = txt
        elif p.startswith("cor") and n in measures:
            first = re.search(r"(?<![\w'\]])\[([^\]]+)\]", x.expression or "")
            base = first.group(1) if first and first.group(1) in md.measures else None
            t = md.target_of(base) if base else None
            if base and t:
                up = not sd.down_is_good(base)
                ok = (syn.total(base) >= syn.total(t)) if up else (syn.total(base) <= syn.total(t))
                sample["colors"][n] = {"total": GOOD if ok else BAD}
    return sample


def build(spec: dict, report: Path, theme: Path, layout: Path) -> str:
    layout.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = pbir_layout.main([str(layout), str(report), "--theme", str(theme)])
    if code:
        sys.exit(f"report.py: the layout engine refused the design:\n{out.getvalue()}")
    return out.getvalue()


def locate(spec: dict, finding: dict):
    """The spec row and visual a critique finding is about: by the visual's folder name (the engine derives it
    from the page and the visual's key), else by its title."""
    for p in spec["pages"]:
        if p["name"] != finding["page"]:
            continue
        for r in p.get("rows", []):
            for v in r.get("visuals", []):
                first = (v.get("measure") or v.get("category") or v.get("details")
                         or (v.get("columns") or v.get("rows") or [""])[0])
                key = v.get("key") or f"{v.get('type')}-{first}"
                names = {v.get("id") or pbir_layout.hid("visual", p["name"], key),
                         v.get("varId") or pbir_layout.hid("visual", p["name"], key + "-var")}
                if finding.get("visual") in names:
                    return r, v
        title = finding.get("title", "")
        for r in p.get("rows", []):
            for v in r.get("visuals", []):
                if title and title in (v.get("title"), v.get("label")):
                    return r, v
    return None, None


def full_list_page(spec: dict, table: dict) -> str | None:
    """When a summary table keeps only its top rows, every row still has a home: a page with the whole list,
    tall enough to scroll in Power BI. Returns the page name, or None when one already exists."""
    many = plural_of(col_of(table["columns"][0])).capitalize()
    if any(p["name"] == many for p in spec["pages"]):
        return None
    full = {k: v for k, v in table.items() if k not in ("top", "key", "id", "items")}
    full["title"] = f"{'Todas as' if article(many) == 'As' else 'Todos os'} {many.lower()}, por {label(table['sortBy'].rsplit(' ', 1)[0]).lower()}" \
        if table.get("sortBy") else f"{'Todas as' if article(many) == 'As' else 'Todos os'} {many.lower()}"
    full["key"] = "lista-completa"
    page = {"name": many, "icon": "list-details", "rows": [{"height": 616, "visuals": [full]}]}
    docs = next((i for i, p in enumerate(spec["pages"]) if plain(p["name"]).startswith("document")), len(spec["pages"]))
    spec["pages"].insert(docs, page)
    return many


def fix(spec: dict, findings: list[dict], keep_all: bool = False, widths: dict | None = None) -> list[str]:
    """Apply the obvious fix for each critique finding; return what was changed. keep_all (restyle): a table
    cut to its top rows also gets a page with the full list, so no information is lost."""
    done, widened = [], {}
    for f in findings:
        row, v = locate(spec, f)
        if not v:
            continue
        msg = f.get("message", "")
        if f["kind"] == "rows":
            m = re.search(r'"top": (\d+)', msg)
            if m and v.get("type") == "list" and not v.get("top"):
                v["top"] = int(m.group(1))
                item = v.get("item", "")
                many = plural_of(col_of(item))
                v["title"] = f"{article(many)} {v['top']} {many.lower()} com mais {label(v['values'][0]).lower()}"
                done.append(f"{f['page']}: list limited to the {v['top']} rows that fit")
            elif m and v.get("type") == "tableEx" and not v.get("top"):
                v["top"] = int(m.group(1))
                if v.get("columns") and v.get("sortBy"):
                    many = plural_of(col_of(v["columns"][0]))
                    v["title"] = (f"{article(many)} {v['top']} {many.lower()} com mais "
                                  f"{label(v['sortBy'].rsplit(' ', 1)[0]).lower()}")
                done.append(f"{f['page']}: table limited to the {v['top']} rows that fit (Top N filter)")
                if keep_all:
                    page = full_list_page(spec, v)
                    if page:
                        done.append(f"the full list is on the new page '{page}' (it scrolls)")
        elif f["kind"] == "truncated" and v.get("type") == "clusteredBarChart":
            m = re.search(r"\((\d+) px of text in (\d+) px\)", msg)
            w = (widths or {}).get(f.get("visual"))
            if m and w:                                    # the share of the width these names need, at once
                want = min(50, -(-(int(m.group(1)) + 14) * 100 // max(w - 24, 1)))
                if want > v.get("labelWidth", 0):
                    v["labelWidth"] = want
                    widened[id(v)] = (f["page"], v)
        elif f["kind"] == "clipped" and v.get("type") in ("kpi", "kpiCard") and row is not None and len(row["visuals"]) > 3:
            drop = row["visuals"][-1] if row["visuals"][-1] is not v else row["visuals"][-2]
            row["visuals"].remove(drop)
            done.append(f"{f['page']}: KPI '{drop.get('label')}' removed so the other cards have room")
        elif f["kind"] == "truncated" and v.get("type") == "ring":
            n, cat = (v.get("values") or [None])[0], v.get("category")
            if n and cat:                                  # names too long for the legend: sorted bars instead
                key = v.get("key")
                v.clear()
                v.update({"type": "clusteredBarChart", "category": cat, "values": [n], "sort": "desc",
                          "title": f"{label(n)} por {label(col_of(cat)).lower()}",
                          "alt": f"{label(n)} por {label(col_of(cat)).lower()}, do maior para o menor"})
                if key:
                    v["key"] = key
                done.append(f"{f['page']}: ring of {col_of(cat)} became sorted bars (names were cut)")
        elif f["kind"] == "truncated" and v.get("type") == "clusteredColumnChart":
            v["type"] = "clusteredBarChart"
            done.append(f"{f['page']}: '{v.get('title')}' became a bar chart (labels were cut)")
        elif f["kind"] == "truncated" and "title" in v and msg.startswith(f"'{str(v['title'])[:20]}"):
            v["title"] = v["title"].split(":")[0].split(",")[0][:48]
            done.append(f"{f['page']}: title shortened to fit")
        elif f["kind"] == "empty" and row is not None and row.get("height") not in ("auto",):
            if v.get("type") == "tableEx":
                row["height"] = "auto"
                v.setdefault("items", 10)
                done.append(f"{f['page']}: table row sized to its rows")
    for page, v in widened.values():
        done.append(f"{page}: names of '{v.get('title')}' get {v['labelWidth']}% of the chart width")
    return done


def visual_widths(report: Path) -> dict:
    out = {}
    for f in report.glob("definition/pages/*/visuals/*/visual.json"):
        try:
            out[f.parent.name] = json.loads(f.read_text(encoding="utf-8-sig"))["position"]["width"]
        except (ValueError, KeyError):
            pass
    return out


def look(report: Path, sample: dict) -> list[dict] | None:
    from preview_pbir import Preview, critique
    return critique(Preview(report, sample))


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except ValueError:
                pass
    ap = argparse.ArgumentParser(prog="report.py", description=__doc__.splitlines()[0])
    ap.add_argument("project", type=Path, help="folder with <Name>.SemanticModel and <Name>.Report")
    ap.add_argument("--pedido", default="", help="the user's request, in their words (picks the pages)")
    ap.add_argument("--restyle", action="store_true", help="improve the existing pages instead of designing new ones")
    ap.add_argument("--theme", type=Path, default=THEME, help="theme JSON (default: the skill's accessible theme)")
    ap.add_argument("--spec", type=Path, help="build this layout spec (e.g. an edited layout.json) instead of designing")
    ap.add_argument("--check", action="store_true", help="print the design and the measures; write nothing")
    ap.add_argument("--no-png", action="store_true", help="skip the PNGs of the pages")
    a = ap.parse_args(argv)
    project = a.project.resolve()
    md = Model(project)
    report = project / f"{md.name}.Report"
    if not report.exists():
        report.mkdir()
        new_project.write(report / "definition.pbir", json.dumps({
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definitionProperties/1.0.0/schema.json",
            "version": "4.0", "datasetReference": {"byPath": {"path": f"../{md.name}.SemanticModel"}}}, indent=2))
    designer = Designer(md, a.pedido)
    has_pages = (report / "definition" / "pages").exists() and any((report / "definition" / "pages").glob("*/page.json"))
    restyle = a.restyle or (has_pages and re.search(r"reestil|amador|profission|melhor|redesenh|restyle|bonit|padr",
                                                    plain(a.pedido)) is not None)
    if a.spec:
        spec, before, mode = json.loads(a.spec.read_text(encoding="utf-8")), set(), "spec"
        if has_pages:
            before = {f"{e}[{p}]" for e, p in _visual_fields(report)}
    elif restyle and has_pages:
        before = {f"{e}[{p}]" if not str(p).startswith("[") else p for e, p in _visual_fields(report)}
        ex = pbir_layout.Extractor(report)
        spec = enhance(ex.run(), md, designer)
        mode = "restyle"
    else:
        spec, before, mode = designer.spec(), set(), "new"
    spec = keys(spec)
    if a.check:
        print(json.dumps(spec, ensure_ascii=False, indent=1))
        print("measures to add:", [m["name"] for m in md.added])
        return 0
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        tmp = project / ".powerbi-architect" / "layout-check.json"
        tmp.parent.mkdir(exist_ok=True)
        tmp.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        code = pbir_layout.main([str(tmp), str(report), "--check"])
        tmp.unlink()
    if code:                                             # nothing written: the model stays as it was
        sys.exit(f"report.py: the layout engine refused the design:\n{out.getvalue()}")
    added = md.write()
    state = project / ".powerbi-architect"
    state.mkdir(exist_ok=True)
    layout = project / "layout.json"
    build(spec, report, a.theme, layout)
    sample = make_sample(spec, md)
    (project / "sample.json").write_text(json.dumps(sample, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    fixes: list[str] = []
    findings = look(report, sample)
    for _ in range(3):
        if not findings:
            break
        changed = fix(spec, findings, keep_all=(mode == "restyle"), widths=visual_widths(report))
        if not changed:
            break
        fixes += changed
        build(spec, report, a.theme, layout)
        sample = make_sample(spec, md)
        (project / "sample.json").write_text(json.dumps(sample, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        findings = look(report, sample)
    issues = audit_pbip.audit(project)
    scores = audit_pbip.harmony(project, issues)
    sev = {k: sum(1 for i in issues if i["severity"] == k) for k in ("BLOCKER", "IMPORTANT", "SUGGESTION")}
    lost = []
    if before:
        after = {f"{e}[{p}]" for e, p in _visual_fields(report)}
        lost = sorted(x for x in before if x not in after and x.split("[", 1)[-1].rstrip("]") not in
                      {y.split("[", 1)[-1].rstrip("]") for y in after})
    pngs = 0
    if not a.no_png:
        from preview_pbir import Preview, screenshot
        try:
            pngs = screenshot(Preview(report, sample), False, project / "preview")
        except Exception:                                    # noqa: BLE001 - no browser: the HTML still works
            pngs = 0
        from preview_pbir import Preview as P
        (project / "preview.html").write_text(P(report, sample).render(), encoding="utf-8")
    # ---- summary (short: it is read by an agent)
    print(f"[ok] {mode}: {md.name}.Report, {len(spec['pages'])} page(s): " + " | ".join(
        f"{p['name']} ({sum(len(r.get('visuals', [])) for r in p.get('rows', []))} visuals)" for p in spec["pages"]))
    if designer.kpis and mode == "new":
        print(f"- KPIs: {', '.join(designer.kpis)}; main: {designer.main}; compare: {designer.entity or '-'}; "
              f"split by: {designer.split_dim or '-'}")
    if added:
        print(f"- measures added to {md.mtable} ({len(added)}): {', '.join(added)}")
    for x in fixes:
        print(f"- fixed: {x}")
    if findings:
        for f in findings[:8]:
            print(f"- critique: {f['page']} › {f.get('type')}: [{f['kind']}] {f['message']}")
    else:
        print(f"- critique: 0 findings{' (no browser: not measured)' if findings is None else ''}")
    print(f"- audit: {sev['BLOCKER']} blocker(s), {sev['IMPORTANT']} important, {sev['SUGGESTION']} suggestion(s); "
          f"harmony {', '.join(f'{p} {s}' for _, p, s in scores) or '-'}")
    for i in [i for i in issues if i["severity"] != "SUGGESTION"][:6]:
        print(f"  {i['severity']} {i['rule']} {i.get('message', '')[:140]}")
    if lost:
        print(f"- LOST from the old report: {', '.join(lost)}")
    print(f"- files: layout.json (to change a page: edit it, then report.py <folder> --spec layout.json), "
          f"sample.json, preview/ ({pngs} PNG), preview.html")
    bad = sev["BLOCKER"] or (findings or []) or lost or any(s < 90 for _, _, s in scores)
    return 1 if bad else 0


def _visual_fields(report: Path) -> set:
    used: set = set()
    for f in report.rglob("visual.json"):
        try:
            v = json.loads(f.read_text(encoding="utf-8-sig")).get("visual", {})
        except ValueError:
            continue
        _walk(v.get("query", {}), used)
    return used


def _walk(o, out: set) -> None:
    if isinstance(o, dict):
        e = o.get("Expression")
        if isinstance(e, dict) and "Property" in o:
            ent = (e.get("SourceRef") or {}).get("Entity")
            if ent:
                out.add((ent, o["Property"]))
        for v in o.values():
            _walk(v, out)
    elif isinstance(o, list):
        for v in o:
            _walk(v, out)


if __name__ == "__main__":
    raise SystemExit(main())
