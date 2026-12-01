"""scripts/report.py and scripts/sample_data.py: one command from a model to a finished report, and samples
whose numbers agree with the model's DAX. Standard library only."""
import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "powerbi-architect" / "scripts"
EXAMPLE = ROOT / "examples" / "contas-a-receber"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT / "tests"))
import audit_pbip  # noqa: E402
import new_project  # noqa: E402
import pbir_layout  # noqa: E402
import report  # noqa: E402
import sample_data as sd  # noqa: E402
from legacy_report import make_legacy  # noqa: E402


def model_only(kit: str, out: Path, name: str) -> None:
    """A starter kit's model with an empty report: what a user brings when they ask for a report."""
    k = json.loads((SCRIPTS.parent / "templates" / "starter-kits" / f"{kit}.json").read_text(encoding="utf-8"))
    new_project.generate(k, out, name, "localhost", "dw", None)
    rp = out / f"{name}.Report"
    pbir = (rp / "definition.pbir").read_text(encoding="utf-8")
    shutil.rmtree(rp)
    rp.mkdir()
    (rp / "definition.pbir").write_text(pbir, encoding="utf-8")
    for f in ("layout.json", "README.md", "preview-sample.json"):
        (out / f).unlink()
    shutil.rmtree(out / ".powerbi-architect", ignore_errors=True)


def run(*args) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = report.main([str(a) for a in args])
    return code, out.getvalue()


class TestSampleData(unittest.TestCase):
    def test_numbers_look_like_power_bi_in_pt_br(self):
        self.assertEqual(sd.fmt(0.914, "0.0%"), "91,4%")
        self.assertEqual(sd.fmt(3.1e6, r"\R\$ #,0", compact=True), "R$ 3,1 mi")
        self.assertEqual(sd.fmt(3.1e6, r"\R\$ #,0"), "R$ 3.100.000")
        self.assertEqual(sd.fmt(48210, "#,0"), "48.210")
        self.assertEqual(sd.fmt(12.5, r"\R\$ #,0.00"), "R$ 12,50")
        self.assertEqual(sd.fmt(0.023, "+0.0%;-0.0%;0.0%"), "+2,3%")

    def test_members_come_from_the_column_name(self):
        self.assertEqual(sd.members("dm_cidade[Região]")[0], "Sudeste")
        self.assertEqual(len(sd.members("dm_calendario[Ano-Mês]")), 12)
        self.assertEqual(len(sd.members("dm_transportadora[Transportadora]")), 10)
        self.assertEqual(sd.members("x[Coisa]")[0], "Coisa A")

    def test_values_follow_the_dax(self):
        ex = {"Valor Aberto": "SUM ( ft[v] )", "Valor Vencido": "CALCULATE ( [Valor Aberto], ft[d] > 0 )",
              "% Vencido": "DIVIDE ( [Valor Vencido], [Valor Aberto] )", "Custo": "SUM ( ft[c] )",
              "Margem": "[Valor Aberto] - [Custo]", "Meta % Vencido": "0.15",
              "Titulo": '"Vencido: " & FORMAT ( [% Vencido], "0.0%" )'}
        fm = {"Valor Aberto": r"\R\$ #,0", "Valor Vencido": r"\R\$ #,0", "% Vencido": "0.0%", "Custo": r"\R\$ #,0",
              "Margem": r"\R\$ #,0", "Meta % Vencido": "0%"}
        syn = sd.Synth(fm, ex)
        self.assertLess(syn.total("Valor Vencido"), syn.total("Valor Aberto"))
        self.assertAlmostEqual(syn.total("% Vencido"), syn.total("Valor Vencido") / syn.total("Valor Aberto"))
        self.assertLess(syn.total("Custo"), syn.total("Valor Aberto"))           # a cost is a slice of revenue
        self.assertEqual(syn.total("Meta % Vencido"), 0.15)                       # constants are read, not invented
        labels = sd.members("dm_regional[Regional]")
        a, v, p = (syn.by(m, labels, "dm_regional[Regional]") for m in ("Valor Aberto", "Valor Vencido", "% Vencido"))
        for x, y, z in zip(a, v, p):
            self.assertAlmostEqual(z, y / x)
        self.assertAlmostEqual(sum(a), syn.total("Valor Aberto"))
        self.assertEqual(sd.evaluate_text(ex["Titulo"], syn), f"Vencido: {sd.fmt(syn.total('% Vencido'), '0.0%')}")
        self.assertIsNone(sd.evaluate_text('IF ( [x] > 0, "a", "b" )', syn))

    def test_series_are_written_in_display_units(self):
        x = sd.make_sample({"Custo": r"\R\$ #,0", "% No Prazo": "0.0%"}, ["dm_r[Região]"], ["Custo", "% No Prazo"])
        tot = sd.Synth({"Custo": r"\R\$ #,0"}).total("Custo")
        self.assertTrue(x["measures"]["Custo"].endswith(" mi"))
        self.assertAlmostEqual(sum(x["series"]["Custo@dm_r[Região]"]), tot / 1e6, places=2)
        self.assertTrue(all(1 < v < 100 for v in x["series"]["% No Prazo@dm_r[Região]"]))
        self.assertEqual(report.plural_of("Centro de Custo"), "Centros de custo")
        self.assertEqual(report.article("Transportadoras"), "As")
        self.assertEqual(report.article("Clientes"), "Os")

    def test_direction_of_good(self):
        for name in ("Custo Frete", "% Devolução", "Atraso Médio (dias)", "Turnover Mensal"):
            self.assertTrue(sd.down_is_good(name), name)
        for name in ("Receita", "% No Prazo", "% Dentro do SLA", "Entregas"):
            self.assertFalse(sd.down_is_good(name), name)


class TestReport(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_model_becomes_a_finished_report(self):
        model_only("vendas", self.tmp / "v", "Vendas")
        code, out = run(self.tmp / "v", "--pedido", "visão geral e uma página comparando os clientes", "--no-png")
        self.assertEqual(code, 0, out)
        spec = json.loads((self.tmp / "v" / "layout.json").read_text(encoding="utf-8"))
        names = [p["name"] for p in spec["pages"]]
        self.assertEqual(names, ["Visão Geral", "Clientes", "Documentação"])
        kpis = [v for v in spec["pages"][0]["rows"][0]["visuals"]]
        self.assertTrue(all(v["type"] == "kpiCard" and v.get("trend") for v in kpis), kpis)
        margin = next(v for v in kpis if v["measure"] == "% Margem")
        self.assertEqual(margin.get("reference"), "Meta % Margem")             # the card compares with the target
        visuals = [v for r in spec["pages"][0]["rows"] for v in r["visuals"]]
        trend = next(v for v in visuals if v["type"] == "trend")
        self.assertEqual(trend["category"], "_Granularidade[Granularidade]")   # Mês · Trimestre · Ano
        self.assertTrue(trend.get("compare"))                                   # last year
        # the parts of the whole: a ring, or sorted bars when a wider font cuts names in the ring's legend
        self.assertTrue({"ring", "clusteredBarChart"} & {v["type"] for v in visuals})
        self.assertIn("list", {v["type"] for v in visuals})
        issues = audit_pbip.audit(self.tmp / "v")
        self.assertFalse([i for i in issues if i["severity"] == "BLOCKER"], issues)
        self.assertTrue(all(s >= 90 for _, _, s in audit_pbip.harmony(self.tmp / "v", issues)))
        tmdl = (self.tmp / "v" / "Vendas.SemanticModel" / "definition" / "tables" / "_Medidas.tmdl").read_text(encoding="utf-8")
        before = tmdl.count("\tmeasure ")
        self.assertIn("Receita AA", tmdl)                                       # reused, not duplicated
        self.assertEqual(tmdl.count("measure 'Receita AA'"), 1)
        self.assertEqual(tmdl.count("\t/// "), tmdl.count("\tmeasure "))  # every measure is described
        code, out = run(self.tmp / "v", "--no-png")                       # a second run changes nothing in the model
        tmdl2 = (self.tmp / "v" / "Vendas.SemanticModel" / "definition" / "tables" / "_Medidas.tmdl").read_text(encoding="utf-8")
        self.assertEqual(tmdl2.count("\tmeasure "), before)
        self.assertNotIn("measures added", out)

    def test_restyle_keeps_every_field_and_reaches_the_standard(self):
        p = self.tmp / "c"
        p.mkdir()
        shutil.copytree(EXAMPLE / "ContasReceber.SemanticModel", p / "ContasReceber.SemanticModel")
        shutil.copy(EXAMPLE / "ContasReceber.pbip", p / "ContasReceber.pbip")
        make_legacy(EXAMPLE / "ContasReceber.Report", p / "ContasReceber.Report")
        before = report._visual_fields(p / "ContasReceber.Report")
        code, out = run(p, "--pedido", "deixe com padrão profissional sem perder informação", "--no-png")
        self.assertEqual(code, 0, out)
        self.assertIn("restyle", out)
        self.assertNotIn("LOST", out)
        after = report._visual_fields(p / "ContasReceber.Report")
        self.assertFalse({x[1] for x in before} - {x[1] for x in after})
        types = {json.loads(f.read_text(encoding="utf-8"))["visual"]["visualType"]
                 for f in (p / "ContasReceber.Report").rglob("visual.json")}
        self.assertNotIn("pieChart", types)
        spec = json.loads((p / "layout.json").read_text(encoding="utf-8"))
        self.assertEqual(spec["pages"][-1]["name"], "Documentação")
        cards = [v for r in spec["pages"][0]["rows"] for v in r["visuals"] if v["type"] == "kpiCard"]
        self.assertEqual(len(cards), 4)                                         # the old cards, on the standard
        names = [pg["name"] for pg in spec["pages"]]
        self.assertIn("Clientes", names)                                        # the full list survives the Top N

    def test_sample_for_any_report(self):
        model_only("estoque", self.tmp / "e", "Estoque")
        run(self.tmp / "e", "--no-png")
        s = report.sample_for_report(self.tmp / "e")
        self.assertTrue(s["fields"] and s["measures"] and s["values"])


class TestLabelWidth(unittest.TestCase):
    def spec(self, **v):
        bar = {"type": "clusteredBarChart", "category": "dm_cliente[Cliente]", "values": ["Valor Vencido"],
               "title": "t", "alt": "a", **v}
        return {"app": "A", "measures": "_Medidas", "pages": [{"name": "P", "rows": [{"height": 248, "visuals": [bar]}]}]}

    def test_bar_names_get_the_width_they_need(self):
        with tempfile.TemporaryDirectory() as d:
            rep = Path(d) / "X.Report"
            pbir_layout.Builder(self.spec(labelWidth=35)).build(rep)
            v = next(json.loads(f.read_text(encoding="utf-8")) for f in rep.rglob("visual.json")
                     if json.loads(f.read_text(encoding="utf-8"))["visual"]["visualType"] == "clusteredBarChart")
            mm = v["visual"]["objects"]["categoryAxis"][0]["properties"]["maxMarginFactor"]
            self.assertEqual(mm["expr"]["Literal"]["Value"], "35L")
            got = pbir_layout.Extractor(rep).run()
            bars = [x for p in got["pages"] for r in p["rows"] for x in r["visuals"] if x["type"] == "clusteredBarChart"]
            self.assertEqual(bars[0]["labelWidth"], 35)
        for bad in (5, 70):
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as d, self.assertRaises(pbir_layout.SpecError):
                pbir_layout.Builder(self.spec(labelWidth=bad)).build(Path(d) / "X.Report")


if __name__ == "__main__":
    unittest.main()
