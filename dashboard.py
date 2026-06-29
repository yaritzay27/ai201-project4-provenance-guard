"""Human-readable analytics dashboard rendering."""

from __future__ import annotations

from html import escape
from typing import Any


def render_dashboard(analytics: dict[str, Any]) -> str:
    """Render database-derived analytics as a small standalone HTML page."""
    attribution_rows = "".join(
        (
            "<tr>"
            f"<td>{escape(label.replace('_', ' ').title())}</td>"
            f"<td>{analytics['attribution_counts'][label]}</td>"
            f"<td>{analytics['attribution_percentages'][label]:.1f}%</td>"
            "</tr>"
        )
        for label in ("likely_ai", "uncertain", "likely_human")
    )
    content_rows = "".join(
        (
            "<tr>"
            f"<td>{escape(content_type.title())}</td>"
            f"<td>{count}</td>"
            "</tr>"
        )
        for content_type, count in analytics["content_type_counts"].items()
    )

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Provenance Guard Analytics</title>
  <style>
    :root {{
      color-scheme: light;
      --ink: #172033;
      --muted: #5f6b7a;
      --line: #dce2ea;
      --paper: #ffffff;
      --wash: #f4f7fb;
      --accent: #335cce;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--wash);
      color: var(--ink);
      font: 16px/1.5 system-ui, sans-serif;
    }}
    main {{ width: min(1080px, calc(100% - 32px)); margin: 40px auto; }}
    h1 {{ margin-bottom: 4px; }}
    .subtitle {{ color: var(--muted); margin-top: 0; }}
    .cards {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
      gap: 16px;
      margin: 28px 0;
    }}
    .card, section {{
      background: var(--paper);
      border: 1px solid var(--line);
      border-radius: 12px;
      box-shadow: 0 4px 18px rgba(23, 32, 51, 0.05);
    }}
    .card {{ padding: 20px; }}
    .card span {{ color: var(--muted); display: block; font-size: 0.9rem; }}
    .card strong {{ color: var(--accent); display: block; font-size: 2rem; }}
    .tables {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
      gap: 16px;
    }}
    section {{ padding: 20px; }}
    section h2 {{ margin-top: 0; }}
    table {{ border-collapse: collapse; width: 100%; }}
    th, td {{ border-bottom: 1px solid var(--line); padding: 10px; text-align: left; }}
    th {{ color: var(--muted); font-size: 0.85rem; text-transform: uppercase; }}
    footer {{ color: var(--muted); font-size: 0.85rem; margin-top: 24px; }}
  </style>
</head>
<body>
  <main>
    <h1>Provenance Guard Analytics</h1>
    <p class="subtitle">Detection patterns and accountability metrics from saved records.</p>
    <div class="cards">
      <div class="card"><span>Total submissions</span><strong>{analytics['total_submissions']}</strong></div>
      <div class="card"><span>Appeal rate</span><strong>{analytics['appeal_rate'] * 100:.1f}%</strong></div>
      <div class="card"><span>Average confidence</span><strong>{analytics['average_confidence']:.2f}</strong></div>
      <div class="card"><span>Verified Human usage</span><strong>{analytics['verified_human_rate'] * 100:.1f}%</strong></div>
    </div>
    <div class="tables">
      <section>
        <h2>Detection patterns</h2>
        <table>
          <thead><tr><th>Attribution</th><th>Count</th><th>Share</th></tr></thead>
          <tbody>{attribution_rows}</tbody>
        </table>
      </section>
      <section>
        <h2>Content types</h2>
        <table>
          <thead><tr><th>Type</th><th>Count</th></tr></thead>
          <tbody>{content_rows}</tbody>
        </table>
      </section>
    </div>
    <footer>
      {analytics['appealed_submissions']} unique appealed submission(s);
      {analytics['verified_human_submissions']} submission(s) used a valid
      Verified Human credential. Generated {escape(analytics['generated_at'])}.
    </footer>
  </main>
</body>
</html>"""
