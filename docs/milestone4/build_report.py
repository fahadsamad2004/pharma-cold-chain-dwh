"""Renders docs/milestone4/report_template.html to Milestone.4.Report.pdf.
Uses the live Grafana screenshots img/live_ier1.png .. live_ier3.png when they exist, otherwise the wireframes.
    python docs/milestone4/build_report.py"""
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
FIGS = [("live_eet1.png", "wire_eet1_excursions.png", "EET 1 Excursion Heatmap"),
        ("live_eet2.png", "wire_eet2_carrier.png", "EET 2 Carrier OTIF and Freight"),
        ("live_eet3.png", "wire_eet3_trace.png", "EET 3 Traceability and Recall")]
html = (HERE / "report_template.html").read_text()
for i, (live, wire, name) in enumerate(FIGS, 1):
    if (HERE / "img" / live).exists():
        fig = (f'<img src="img/{live}"><div class="cap">Figure {i + 1}. Live Grafana dashboard {name} after EET refresh 2 '
               f'(data through 28 Feb 2026). The detail row is collapsed and opens with one click.</div>')
    else:
        fig = (f'<img src="img/{wire}" style="width:62%"><div class="cap">Figure {i + 1}. Layout of {name} '
               f'(generated from the dashboard JSON).</div>')
    html = html.replace(f"%%FIG{i}%%", fig)
out_html = HERE / "report.html"
out_html.write_text(html)
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page()
    pg.goto(out_html.resolve().as_uri())
    pg.wait_for_timeout(800)
    pg.pdf(path=str(HERE.parent.parent / "Milestone.4.Report.pdf"), format="A4", print_background=True)
    b.close()
print("wrote Milestone.4.Report.pdf")
