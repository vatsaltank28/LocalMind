"""The small corpus behind the worked example in skills/localmind/references/answering.md.

tests/test_skill.py rebuilds it and checks that every citation in that example is really produced by LocalMind.
"""

from __future__ import annotations

from pathlib import Path

DATABASES_MD = """# Database notes

## Transactions

A transaction is all-or-nothing: either every statement commits or none do. ACID stands for atomicity,
consistency, isolation and durability.

## Isolation levels

Read committed prevents dirty reads. Serializable prevents phantom reads but costs throughput.
"""


def build(folder: Path) -> list[Path]:
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate

    folder.mkdir(parents=True, exist_ok=True)
    st = getSampleStyleSheet()
    pdf = folder / "networking notes.pdf"
    SimpleDocTemplate(str(pdf)).build([
        Paragraph("TCP Congestion Control", st["Title"]),
        Paragraph("Slow start doubles the congestion window every round trip until it reaches the slow start "
                  "threshold. Congestion avoidance then grows the window linearly.", st["BodyText"]),
        PageBreak(),
        Paragraph("Fast Recovery", st["Heading1"]),
        Paragraph("After three duplicate ACKs, TCP halves the window and retransmits the lost segment.",
                  st["BodyText"]),
    ])
    md = folder / "databases.md"
    md.write_text(DATABASES_MD, encoding="utf-8")
    return [pdf, md]
