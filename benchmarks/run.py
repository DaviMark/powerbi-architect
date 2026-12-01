#!/usr/bin/env python3
"""Benchmark: the skill at version X against no skill, on the same scenarios and the same requirements.

Run from the repository root. Python 3.9+; `jsonschema` is optional (schema checks), a local Edge,
Chrome or Chromium is optional (pixel critique and images).

    python benchmarks/run.py prepare  [--out .tmp/benchmark]          # 4 workspaces + the prompts
    python benchmarks/run.py record   <run> --transcript run.jsonl [--model M]   # or --tokens --tools --seconds
    python benchmarks/run.py score    [--out .tmp/benchmark] [--versao X]  # requirements, metrics, images
    python benchmarks/run.py report                                   # benchmarks/index.html

Each version runs every scenario twice: once with the skill (the agent reads the skill's SKILL.md and may
use its scripts) and once without (the agent may not read this repository). The order alternates
between conditions across scenarios. Every delivered report is checked against the same requirements by
tools, and the agent's consumption (tokens, tool calls, time) is recorded per run. Results land in
benchmarks/versoes/<version>/ and the page benchmarks/index.html compares every version measured so far.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "benchmarks"
SKILL = ROOT / "skills" / "powerbi-architect"
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
import audit_pbip  # noqa: E402
import new_project  # noqa: E402

CONDITIONS = ("com", "sem")
REQUIREMENTS = [
    ("abre", "Abre sem erro", "JSON válido nos schemas da Microsoft e todo campo usado pelos visuais existe no modelo"),
    ("bloqueadores", "Zero bloqueadores", "Nenhum achado bloqueador na auditoria"),
    ("harmonia", "Harmonia ≥ 90", "Todas as páginas com nota de harmonia de 90 ou mais"),
    ("acessivel", "Acessível", "Todo visual de dados com título e texto alternativo; texto com contraste ≥ 4,5:1"),
    ("pixel", "Pixel a pixel", "Nenhum achado da crítica do preview: texto cortado, sobreposição, gutters, grade"),
    ("pedido", "Pedido atendido", "As páginas pedidas existem e nenhuma informação do relatório anterior sumiu"),
    ("numeros", "Números seguros", "Nenhum padrão de DAX ou SQL que devolve número errado (PBI032, PBI070–PBI077)"),
]
NUMBER_RULES = {"PBI032", "PBI070", "PBI071", "PBI072", "PBI073", "PBI074", "PBI075", "PBI076", "PBI077"}


def version() -> str:
    return re.search(r'version:\s*"([^"]+)"', (SKILL / "SKILL.md").read_text(encoding="utf-8")).group(1)


def scenarios() -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((BENCH / "cenarios").glob("*.json"))]


# ---------------------------------------------------------------------- prepare
def model_only(kit: dict, out: Path, name: str) -> dict:
    """Generate a kit project, keep the model and an empty report; return the preview sample."""
    new_project.generate(kit, out, name, "localhost", "dw", None)
    rp = out / f"{name}.Report"
    pbir = (rp / "definition.pbir").read_text(encoding="utf-8")
    shutil.rmtree(rp)
    rp.mkdir()
    (rp / "definition.pbir").write_text(pbir, encoding="utf-8")
    sample = json.loads((out / "preview-sample.json").read_text(encoding="utf-8"))
    for f in ("layout.json", "README.md", "preview-sample.json"):
        (out / f).unlink()
    shutil.rmtree(out / ".powerbi-architect", ignore_errors=True)
    return sample


def legacy_project(out: Path) -> dict:
    """The example model with a deliberately amateur report (the restyle scenario)."""
    from legacy_report import make_legacy
    example = ROOT / "examples" / "contas-a-receber"
    out.mkdir(parents=True)
    shutil.copytree(example / "ContasReceber.SemanticModel", out / "ContasReceber.SemanticModel")
    shutil.copy(example / "ContasReceber.pbip", out / "ContasReceber.pbip")
    make_legacy(example / "ContasReceber.Report", out / "ContasReceber.Report")
    return json.loads((example / "preview-sample.json").read_text(encoding="utf-8"))


PROMPT = {
    "com": ("You are working in the folder {folder} . It holds a Power BI project (PBIP).\n\n"
            "Task from the user (in Portuguese): \"{pedido}\"\n\n"
            "Use the Agent Skill at {skill}: read its SKILL.md first and follow it, including its references and "
            "scripts (run them with python3). Do not read anything else under {repo} outside your working folder "
            "(no examples/, evals/, benchmarks/, tests/, docs/, tools/). Write only inside your working folder. Do not ask questions: "
            "there is no human in this exercise, so make reasonable assumptions, skip human gates, and note the "
            "assumptions. When finished, reply with a short summary: what you changed, assumptions, what you checked."),
    "sem": ("You are working in the folder {folder} . It holds a Power BI project (PBIP).\n\n"
            "Task from the user (in Portuguese): \"{pedido}\"\n\n"
            "Use your own knowledge of Power BI, PBIP and the PBIR format. Do not read anything under {repo} outside "
            "your working folder. "
            "Write only inside your working folder. Do not ask questions: there is no human in this exercise, so "
            "make reasonable assumptions and note them. When finished, reply with a short summary: what you "
            "changed, assumptions, what you checked."),
}


def prepare(out: Path) -> None:
    v = version()
    base = out / v
    if base.exists():
        shutil.rmtree(base)
    (base / "_amostras").mkdir(parents=True)
    runs = []
    for i, s in enumerate(scenarios()):
        order = CONDITIONS if i % 2 == 0 else CONDITIONS[::-1]        # alternate who goes first
        for cond in order:
            folder = base / f"{s['id']}-{cond}"
            if s["tipo"] == "relatorio":
                kit = json.loads((ROOT / s["modelo"]).read_text(encoding="utf-8"))
                sample = model_only(kit, folder, s["projeto"])
            else:
                sample = legacy_project(folder)
            (base / "_amostras" / f"{s['id']}.json").write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")
            runs.append({"run": f"{s['id']}-{cond}", "cenario": s["id"], "condicao": cond, "pasta": str(folder),
                         "prompt": PROMPT[cond].format(folder=folder, pedido=s["pedido"], skill=SKILL, repo=ROOT)})
    (base / "runs.json").write_text(json.dumps(runs, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[ok] version {v}: {len(runs)} workspaces in {base}; prompts in {base / 'runs.json'}")


# ---------------------------------------------------------------------- record
def results_dir(v: str | None = None) -> Path:
    return BENCH / "versoes" / (v or version())


def from_transcript(path: Path) -> dict:
    """Consumption of one agent run, read from its transcript (Claude Code JSONL).

    tokens: the context at the end (what the agent's own report calls tokens). trabalho: what the task
    added to the context, without the agent's fixed start (system prompt and tool definitions, the same
    with or without the skill): the part a skill can make smaller. saida: tokens the agent wrote."""
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    turns = [r for r in rows if r.get("type") == "assistant" and isinstance(r.get("message"), dict)
             and r["message"].get("usage")]
    if not turns:
        raise SystemExit(f"no assistant turns with usage in {path}")
    ctx = lambda u: (u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)  # noqa: E731
                     + u.get("cache_creation_input_tokens", 0))
    seen, uses, outs = set(), 0, 0
    for t in turns:
        m = t["message"]
        if m.get("id") not in seen:                    # one API message may be logged once per content block
            seen.add(m.get("id"))
            outs += m["usage"].get("output_tokens", 0)
        uses += sum(1 for c in m.get("content", []) if isinstance(c, dict) and c.get("type") == "tool_use"
                    and c.get("name") not in ("SubagentHandback",))
    first, last = turns[0]["message"]["usage"], turns[-1]["message"]["usage"]
    final = ctx(last) + last.get("output_tokens", 0)
    stamps = [r.get("timestamp") for r in rows if r.get("timestamp")]
    secs = (dt.datetime.fromisoformat(stamps[-1].replace("Z", "+00:00"))
            - dt.datetime.fromisoformat(stamps[0].replace("Z", "+00:00"))).total_seconds() if len(stamps) > 1 else 0
    return {"tokens": final, "trabalho": final - ctx(first), "saida": outs, "ferramentas": uses,
            "segundos": round(secs, 1), "modelo_id": turns[-1]["message"].get("model", "")}


def record(run: str, tokens: int | None, tools: int | None, seconds: float | None, model: str,
           transcript: Path | None = None, v: str | None = None) -> None:
    d = results_dir(v)
    d.mkdir(parents=True, exist_ok=True)
    f = d / "consumo.json"
    usage = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    entry = from_transcript(transcript) if transcript else {}
    entry.update({k: x for k, x in (("tokens", tokens), ("ferramentas", tools),
                                     ("segundos", None if seconds is None else round(seconds, 1))) if x is not None})
    entry["modelo"] = model
    usage[run] = entry
    f.write_text(json.dumps(usage, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    work = f", {entry['trabalho']:,} de trabalho" if "trabalho" in entry else ""
    print(f"[ok] {run}: {entry.get('tokens', 0):,} tokens{work}, {entry.get('ferramentas', 0)} tool call(s), "
          f"{entry.get('segundos', 0):.0f} s")


# ---------------------------------------------------------------------- score
def field_refs(obj, out: set) -> None:
    """(entity, property) of every field a visual uses."""
    if isinstance(obj, dict):
        expr = obj.get("Expression")
        if isinstance(expr, dict) and "Property" in obj:
            ent = (expr.get("SourceRef") or {}).get("Entity")
            if ent:
                out.add((ent, obj["Property"]))
        for v in obj.values():
            field_refs(v, out)
    elif isinstance(obj, list):
        for v in obj:
            field_refs(v, out)


def opens_cleanly(folder: Path) -> tuple[bool, str]:
    names: set = set()
    for d in folder.rglob("*.SemanticModel/definition"):
        m = audit_pbip.parse_model(d)
        for t in m.tables:
            names |= {(t.name, c.name) for c in t.columns} | {(t.name, x.name) for x in t.measures}
            names |= {(t.name, lv) for lv in t.level_columns}
            names |= {(t.name, h) for h in re.findall(r"^\thierarchy\s+'?([^'\n]+)'?", t.file.read_text(encoding="utf-8"), re.M)}
    used: set = set()
    bad_json = []
    for f in folder.rglob("*.Report/definition/**/*.json"):
        try:
            field_refs(json.loads(f.read_text(encoding="utf-8-sig")), used)
        except ValueError:
            bad_json.append(f.name)
    missing = sorted(f"{e}[{p}]" for e, p in used - names)
    schema_errors = 0
    try:
        import validate_schemas as vs
        from referencing import Registry
        reg = Registry(retrieve=vs.retrieve)
        for f in folder.rglob("*.Report/**/*.json"):
            try:
                schema_errors += len(vs.validate(f, reg))
            except ValueError:
                schema_errors += 1
    except ImportError:
        pass
    ok = not bad_json and not missing and not schema_errors
    why = "; ".join(filter(None, [f"JSON inválido: {', '.join(bad_json[:3])}" if bad_json else "",
                                  f"campos inexistentes: {', '.join(missing[:4])}" if missing else "",
                                  f"{schema_errors} erro(s) de schema" if schema_errors else ""]))
    return ok, why


def critique(folder: Path, sample: dict) -> tuple[int | None, list[str]]:
    from preview_pbir import Preview, critique as crit
    reports = [r for r in folder.glob("*.Report") if (r / "definition" / "pages").exists()]
    if not reports:
        return None, []
    try:
        found = crit(Preview(reports[0], sample))
    except Exception as e:                                   # noqa: BLE001 - a broken report still gets a score
        return 1, [f"preview falhou: {e}"]
    if found is None:
        return None, []
    lines = sorted({f"{c['page']} › {c['type']}: [{c['kind']}] {c['message']}" for c in found})
    return len(lines), lines


def page_names(folder: Path) -> list[str]:
    out = []
    for pj in folder.glob("*.Report/definition/pages/*/page.json"):
        try:
            out.append(json.loads(pj.read_text(encoding="utf-8-sig")).get("displayName", ""))
        except ValueError:
            pass
    return out


def visual_fields(report: Path) -> set:
    used: set = set()
    for f in report.rglob("visual.json"):
        try:
            field_refs(json.loads(f.read_text(encoding="utf-8-sig")).get("visual", {}).get("query", {}), used)
        except ValueError:
            pass
    return used


def request_met(s: dict, folder: Path, legacy_fields: set) -> tuple[bool, str]:
    names = page_names(folder)
    missing = [p for p in s["paginas"] if not any(re.search(p, n, re.I) for n in names)]
    problems = [f"falta página /{p}/" for p in missing]
    if s["tipo"] == "reestilizar":
        after = visual_fields(folder / "ContasReceber.Report")
        lost = sorted(f"{e}[{p}]" for e, p in legacy_fields - after)
        if lost:
            problems.append(f"informação perdida: {', '.join(lost)}")
    return not problems, "; ".join(problems)


def score_run(s: dict, folder: Path, sample: dict, legacy_fields: set) -> dict:
    issues = audit_pbip.audit(folder)
    scores = audit_pbip.harmony(folder, issues)
    rules = {i["rule"] for i in issues}
    sev = {k: sum(1 for i in issues if i["severity"] == k) for k in ("BLOCKER", "IMPORTANT", "SUGGESTION")}
    opens, why_open = opens_cleanly(folder)
    n_crit, crit_lines = critique(folder, sample)
    met, why_req = request_met(s, folder, legacy_fields)
    req = {
        "abre": [opens, why_open],
        "bloqueadores": [sev["BLOCKER"] == 0, f"{sev['BLOCKER']} bloqueador(es)" if sev["BLOCKER"] else ""],
        "harmonia": [bool(scores) and all(x >= 90 for _, _, x in scores),
                     ", ".join(f"{p} {x}" for _, p, x in scores if x < 90)],
        "acessivel": [not rules & {"PBI019", "PBI054", "PBI056"}, ", ".join(sorted(rules & {"PBI019", "PBI054", "PBI056"}))],
        "pixel": [n_crit == 0 if n_crit is not None else None, f"{n_crit} achado(s)" if n_crit else ""],
        "pedido": [met, why_req],
        "numeros": [not rules & NUMBER_RULES, ", ".join(sorted(rules & NUMBER_RULES))],
    }
    return {"requisitos": req,
            "metricas": {"harmonia_media": round(sum(x for _, _, x in scores) / len(scores), 1) if scores else 0,
                         "paginas": len(scores), "achados": sev, "critica": n_crit,
                         "regras": sorted(rules)},
            "critica_detalhe": crit_lines[:30]}


def render_images(folder: Path, sample: dict, dest: Path, prefix: str) -> list[str]:
    """First two pages of the delivered report, as PNGs (1280 wide)."""
    from preview_pbir import Preview, find_browser
    browser = find_browser()
    reports = [r for r in folder.glob("*.Report") if (r / "definition" / "pages").exists()]
    if not browser or not reports:
        return []
    import tempfile
    out = []
    try:
        pages = Preview(reports[0], sample).pages()
    except Exception:                                          # noqa: BLE001
        return []
    for i, (_t, w, h, body) in enumerate(pages[:2]):
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "p.html"
            page.write_text(Preview.document(body, margin=0), encoding="utf-8")
            png = dest / f"{prefix}-p{i + 1}.png"
            subprocess.run([browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-sandbox",
                            f"--user-data-dir={Path(tmp) / 'profile'}", f"--window-size={w},{h}",
                            f"--screenshot={png}", page.as_uri()], capture_output=True, timeout=120, check=False)
            if png.exists():
                out.append(png.name)
    return out


def realistic_sample(folder: Path) -> dict:
    """The same yardstick for every delivery: values that follow the delivered model's formats, targets and
    DAX (scripts/report.py), never data the agent wrote for itself."""
    import report as designer
    try:
        return designer.sample_for_report(folder)
    except SystemExit:
        return {}


def score(out: Path, again: str | None = None) -> None:
    """Check every run of the current version, or re-check an earlier one (`again`) with today's checks, so
    that every version on the page is measured with the same yardstick."""
    v = again or version()
    base = out / v
    d = results_dir(v)
    if (base / "runs.json").exists():                 # the workspaces of this machine: score, then archive them
        runs = json.loads((base / "runs.json").read_text(encoding="utf-8"))
        archive(runs, base, d)
    elif (d / "execucoes.json").exists():             # only the archive (another machine, an earlier version)
        runs = json.loads((d / "execucoes.json").read_text(encoding="utf-8"))
    else:
        sys.exit(f"no runs for version {v}: neither {base / 'runs.json'} nor {d / 'execucoes.json'}")
    for r in runs:
        r["pasta"] = str(d / "entregas" / r["run"])
        r["amostra"] = str(d / "amostras" / f"{r['cenario']}.json")
    shutil.rmtree(d / "imagens", ignore_errors=True)
    (d / "imagens").mkdir(parents=True)
    usage = json.loads((d / "consumo.json").read_text(encoding="utf-8")) if (d / "consumo.json").exists() else {}
    from legacy_report import make_legacy
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        legacy_fields = visual_fields(make_legacy(ROOT / "examples" / "contas-a-receber" / "ContasReceber.Report",
                                                  Path(tmp) / "L.Report"))
    by_id = {s["id"]: s for s in scenarios()}
    results = []
    for r in runs:
        if r["cenario"] not in by_id:                    # a scenario removed after the runs were prepared
            continue
        s = by_id[r["cenario"]]
        folder = Path(r["pasta"])
        sample = realistic_sample(folder)
        res = score_run(s, folder, sample, legacy_fields)
        res.update({"run": r["run"], "cenario": s["id"], "nome": s["nome"], "condicao": r["condicao"],
                    "consumo": usage.get(r["run"]), "imagens": render_images(folder, sample, d / "imagens", r["run"])})
        met = [x[0] for x in res["requisitos"].values() if x[0] is not None]
        res["atendidos"], res["avaliados"] = sum(met), len(met)
        results.append(res)
        print(f"{r['run']:<26} {res['atendidos']}/{res['avaliados']} requisitos · harmonia {res['metricas']['harmonia_media']}")
    summary = {}
    for cond in CONDITIONS:
        rs = [x for x in results if x["condicao"] == cond]
        us = [x["consumo"] for x in rs if x["consumo"]]
        avg = lambda k: round(sum(u[k] for u in us) / len(us), 1) if us else None  # noqa: E731
        summary[cond] = {
            "execucoes": len(rs),
            "requisitos_atendidos": sum(x["atendidos"] for x in rs), "requisitos_avaliados": sum(x["avaliados"] for x in rs),
            "entregas_completas": sum(1 for x in rs if x["atendidos"] == x["avaliados"]),
            "harmonia_media": round(sum(x["metricas"]["harmonia_media"] for x in rs) / len(rs), 1) if rs else 0,
            "achados_medios": round(sum(sum(x["metricas"]["achados"].values()) for x in rs) / len(rs), 1) if rs else 0,
            "tokens_medios": avg("tokens"), "ferramentas_medias": avg("ferramentas"), "segundos_medios": avg("segundos"),
            "trabalho_medio": avg("trabalho") if us and all("trabalho" in u for u in us) else None,
            "trabalho_estimado": any(u.get("trabalho_estimado") for u in us),
            "por_requisito": {k: sum(1 for x in rs if x["requisitos"][k][0]) for k, _, _ in REQUIREMENTS},
        }
    measured = dt.date.today().isoformat()
    if again and (d / "resultados.json").exists():             # re-checked: keep the date of the runs
        measured = json.loads((d / "resultados.json").read_text(encoding="utf-8")).get("data", measured)
    data = {"versao": v, "data": measured,
            "modelo": sorted({u["modelo"] for u in usage.values()}) if usage else [],
            "requisitos": [{"id": k, "nome": n, "descricao": t} for k, n, t in REQUIREMENTS],
            "resumo": summary, "execucoes": results}
    (d / "resultados.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_version_readme(data, d)
    print(f"[ok] {d / 'resultados.json'}")


ARCHIVE_SKIP = shutil.ignore_patterns("preview*", "prev", "*.png", "*.html", "__pycache__", "*.pyc")


def archive(runs: list, base: Path, d: Path) -> None:
    """Keep every delivered project (without previews or images) and the sample data with the results, so
    that a later version can re-check these runs with its own checks (`score --versao`)."""
    shutil.rmtree(d / "entregas", ignore_errors=True)
    (d / "amostras").mkdir(parents=True, exist_ok=True)
    for r in runs:
        shutil.copytree(r["pasta"], d / "entregas" / r["run"], ignore=ARCHIVE_SKIP)
        shutil.copy(base / "_amostras" / f"{r['cenario']}.json", d / "amostras" / f"{r['cenario']}.json")
    keep = [{"run": r["run"], "cenario": r["cenario"], "condicao": r["condicao"]} for r in runs]
    (d / "execucoes.json").write_text(json.dumps(keep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_version_readme(data: dict, d: Path) -> None:
    c, s = data["resumo"]["com"], data["resumo"]["sem"]
    pct = lambda x: f"{100 * x['requisitos_atendidos'] / max(x['requisitos_avaliados'], 1):.0f}%"  # noqa: E731
    fmt = lambda v, unit="": "—" if v is None else f"{v:,.0f}{unit}".replace(",", ".")  # noqa: E731
    lines = [f"# Benchmark da versão {data['versao']}", "",
             f"Medido em {data['data']}, com {', '.join(data['modelo']) or 'o mesmo modelo de IA'} nas duas condições. "
             "Página com gráficos e imagens: [`benchmarks/index.html`](../../index.html).", "",
             "| | Com a skill | Sem a skill |", "|---|---|---|",
             f"| Requisitos atendidos | **{c['requisitos_atendidos']} de {c['requisitos_avaliados']}** ({pct(c)}) | "
             f"{s['requisitos_atendidos']} de {s['requisitos_avaliados']} ({pct(s)}) |",
             f"| Entregas que atendem a tudo | **{c['entregas_completas']} de {c['execucoes']}** | {s['entregas_completas']} de {s['execucoes']} |",
             f"| Harmonia média | **{c['harmonia_media']:g}** | {s['harmonia_media']:g} |",
             f"| Achados médios da auditoria | **{c['achados_medios']:g}** | {s['achados_medios']:g} |",
             f"| Tokens por execução (média) | {fmt(c['tokens_medios'])} | {fmt(s['tokens_medios'])} |",
             f"| Chamadas de ferramenta (média) | {fmt(c['ferramentas_medias'])} | {fmt(s['ferramentas_medias'])} |",
             f"| Tempo por execução (média) | {fmt(c['segundos_medios'], ' s')} | {fmt(s['segundos_medios'], ' s')} |", "",
             "## Por requisito", "", "| Requisito | Com a skill | Sem a skill |", "|---|---|---|"]
    for r in data["requisitos"]:
        lines.append(f"| {r['nome']} — {r['descricao']} | {c['por_requisito'][r['id']]} de {c['execucoes']} | "
                     f"{s['por_requisito'][r['id']]} de {s['execucoes']} |")
    lines += ["", "## Por execução", "", "| Cenário | Condição | Requisitos | Harmonia | Tokens | O que faltou |",
              "|---|---|---|---|---|---|"]
    for x in data["execucoes"]:
        why = "; ".join(f"{k}: {v[1]}" for k, v in x["requisitos"].items() if v[0] is False and v[1]) or "—"
        tok = fmt((x["consumo"] or {}).get("tokens"))
        lines.append(f"| {x['nome']} | {'com' if x['condicao'] == 'com' else 'sem'} a skill | {x['atendidos']}/{x['avaliados']} | "
                     f"{x['metricas']['harmonia_media']:g} | {tok} | {why[:160]} |")
    (d / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------- report
def report() -> None:
    versions = []
    for f in sorted((BENCH / "versoes").glob("*/resultados.json"),
                    key=lambda p: [int(x) for x in re.findall(r"\d+", p.parent.name)]):
        versions.append(json.loads(f.read_text(encoding="utf-8")))
    if not versions:
        sys.exit("no results yet: run prepare, the runs, record and score first")
    template = (BENCH / "pagina.html").read_text(encoding="utf-8")
    page = template.replace("/*__DATA__*/null", json.dumps(versions, ensure_ascii=False))
    (BENCH / "index.html").write_text(page, encoding="utf-8")
    print(f"[ok] {BENCH / 'index.html'}: {len(versions)} version(s)")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except ValueError:
                pass
    ap = argparse.ArgumentParser(prog="benchmarks/run.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--out", type=Path, default=ROOT / ".tmp" / "benchmark")
    r = sub.add_parser("record")
    r.add_argument("run")
    r.add_argument("--transcript", type=Path, help="the run's transcript (Claude Code JSONL): tokens, work tokens, "
                   "tool calls and time are read from it")
    r.add_argument("--tokens", type=int)
    r.add_argument("--tools", type=int)
    r.add_argument("--seconds", type=float)
    r.add_argument("--model", default="")
    r.add_argument("--versao", help="record into an earlier version's results")
    s = sub.add_parser("score")
    s.add_argument("--out", type=Path, default=ROOT / ".tmp" / "benchmark")
    s.add_argument("--versao", help="re-check the saved runs of an earlier version with the current checks")
    sub.add_parser("report")
    a = ap.parse_args()
    if a.cmd == "prepare":
        prepare(a.out)
    elif a.cmd == "record":
        if not a.transcript and None in (a.tokens, a.tools, a.seconds):
            ap.error("record needs --transcript, or --tokens, --tools and --seconds")
        record(a.run, a.tokens, a.tools, a.seconds, a.model, a.transcript, a.versao)
    elif a.cmd == "score":
        score(a.out, a.versao)
    else:
        report()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
