"""Renders docs/milestone3/report_template.html to Milestone.3.Report.pdf.
Uses the live Grafana screenshots img/live_ier1.png .. live_ier3.png when they exist, otherwise the wireframes.
    python docs/milestone3/build_report.py"""
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
FIGS = [("live_ier1.png", "wire_ier1_stock.png", "IER 1 Stockout vs Overstock"),
        ("live_ier2.png", "wire_ier2_expiry.png", "IER 2 Near-Expiry Risk Matrix"),
        ("live_ier3.png", "wire_ier3_fefo.png", "IER 3 FEFO Compliance")]
html = (HERE / "report_template.html").read_text()
for i, (live, wire, name) in enumerate(FIGS, 1):
    if (HERE / "img" / live).exists():
        fig = (f'<img src="img/{live}"><div class="cap">Figure {i + 1}. Live Grafana dashboard {name} after IER refresh 2 '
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
    pg.pdf(path=str(HERE.parent.parent / "Milestone.3.Report.pdf"), format="A4", print_background=True)
    b.close()
print("wrote Milestone.3.Report.pdf")
