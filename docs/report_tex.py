"""Build docs/REPORT.pdf from docs/REPORT.md as a LaTeX article (same layout as the VeriClaim report).

Needs pandoc and xelatex. The team table (names, emails) is read from docs/team.local.tex, which is
git-ignored; without it the build prints a placeholder line.

    python docs/report_tex.py
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUBTITLE = r"HackShield Graduate Hackathon 2026 --- MedNumTrust HR Assistant Challenge"
DATE = "20 December 2026"
KEYWORDS = ("HR assistant, NL2SQL, retrieval-augmented generation, access control, row-level security, "
            "k-anonymity, prompt injection, local language models.")

HEADER = r"""
\usepackage{microtype}
\usepackage{float}
\usepackage{caption}
\usepackage{enumitem}
\usepackage{etoolbox}
\usepackage{newunicodechar}
\usepackage[htt]{hyphenat}
\usepackage{xurl}
\captionsetup{font=small,labelfont=bf,skip=6pt}
\setlist{itemsep=2pt,topsep=4pt}
\renewcommand{\arraystretch}{1.1}
\setlength{\parskip}{0.35em}
\setlength{\parindent}{0pt}
\emergencystretch=3em
\AtBeginEnvironment{longtable}{\footnotesize}
\makeatletter\def\verbatim@font{\ttfamily\scriptsize}\makeatother
\newunicodechar{→}{\ensuremath{\rightarrow}}
\newunicodechar{≤}{\ensuremath{\leq}}
\newunicodechar{≥}{\ensuremath{\geq}}
\newunicodechar{≈}{\ensuremath{\approx}}
\newunicodechar{×}{\ensuremath{\times}}
\newunicodechar{−}{\ensuremath{-}}
"""

BEFORE = r"""
\vspace{-1.2em}
\IfFileExists{team.local.tex}{\input{team.local.tex}}{\begin{center}\emph{Team table not available in this build.}\end{center}}

\begin{abstract}
\noindent
ABSTRACT
\end{abstract}

\noindent\textbf{Keywords:} KEYWORDS

\setcounter{section}{-1}
"""


def tex(s: str) -> str:
    for a, b in (("%", r"\%"), ("&", r"\&"), ("_", r"\_"), ("#", r"\#")):
        s = s.replace(a, b)
    return re.sub(r"\*([^*]+)\*", r"\\emph{\1}", s)


def preprocess(md: str) -> tuple[str, str, str]:
    title = re.search(r"^\*\*Title\.\*\* (.+)$", md, re.M).group(1).strip()
    abstract = re.search(r"^\*\*Abstract\.\*\* (.+)$", md, re.M).group(1).strip()
    body = md[md.index("\n## 0."):]
    out, in_appendix = [], False
    for line in body.split("\n"):
        m = re.match(r"^## Appendix [A-Z]\. (.+)$", line)
        if m:
            if not in_appendix:
                out += [r"\newpage", r"\appendix", ""]
                in_appendix = True
            line = "# " + m.group(1)
        elif re.match(r"^## \d+\. ", line):
            line = "# " + re.sub(r"^## \d+\. ", "", line)
        elif re.match(r"^### (\d+|[A-Z])\.\d+ ", line):
            line = "## " + re.sub(r"^### (\d+|[A-Z])\.\d+ ", "", line)
        elif line.strip() == r"\newpage":
            continue
        out.append(line)
    return title, abstract, "\n".join(out)


def main() -> int:
    title, abstract, body = preprocess((HERE / "REPORT.md").read_text(encoding="utf-8"))
    meta = (f"---\ntitle: '`\\textbf{{{title}}}\\\\[6pt] \\large {SUBTITLE}`{{=latex}}'\n"
            f"date: {DATE}\n---\n")
    build = HERE / "build"
    build.mkdir(exist_ok=True)
    (build / "report.md").write_text(meta + body, encoding="utf-8")
    (build / "header.tex").write_text(HEADER, encoding="utf-8")
    (build / "before.tex").write_text(BEFORE.replace("ABSTRACT", tex(abstract)).replace("KEYWORDS", KEYWORDS), encoding="utf-8")
    cmd = ["pandoc", "build/report.md", "-o", "REPORT.pdf", "--pdf-engine=xelatex", "--resource-path=.",
           "-H", "build/header.tex", "-B", "build/before.tex", "--number-sections", "--no-highlight",
           "-V", "documentclass=article", "-V", "fontsize=10pt", "-V", "papersize=a4",
           "-V", "geometry:margin=2cm", "-V", "colorlinks=false", "-V", "hidelinks=true",
           "-M", "secnumdepth=2", "--columns=60"]
    if "--tex" in sys.argv:
        cmd[3] = "REPORT.tex"
        cmd.insert(4, "-s")
    r = subprocess.run(cmd, cwd=HERE)
    print("written" if r.returncode == 0 else "failed", cmd[3])
    return r.returncode


if __name__ == "__main__":
    raise SystemExit(main())
