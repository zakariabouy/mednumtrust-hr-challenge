"""Shared look of the dashboard pages: dark violet theme, serif headlines, bordered cards.

Several details follow the HackShield competition site: the dotted backdrop, capital serif titles with wide spacing, the
outlined badge above a title, small spaced capitals for navigation, and the red to blue gradient on the main button
and on the line at the top of the page. No logo or image of the organisers is used.

Display only. Call apply() right after st.set_page_config(). Colours also live in .streamlit/config.toml (base theme).
Fonts are named with system fallbacks and nothing is fetched from the network, so the pages look the same offline."""
import plotly.graph_objects as go
import plotly.io as pio
import streamlit as st

VOID, SURFACE, BORDER = "#06040D", "#120D24", "#2E2157"
VIOLET, LAVENDER, LILAC, INK = "#6B38FB", "#B79CFF", "#EAE4FF", "#1B103D"
WHITE, MIST, BASELINE = "#FFFFFF", "#A9A4B8", "#8A80B0"
RED, GREEN = "#FF4D5E", "#1FB889"
SITE_RED, SITE_BLUE = "#FF1721", "#0073FF"  # the competition site's two accents, used only as a gradient
SERIF = "'Publico Headline', 'DM Serif Display', 'Playfair Display', 'Libre Baskerville', Georgia, 'Times New Roman', serif"
SANS = "Inter, 'Space Grotesk', 'Plus Jakarta Sans', 'Segoe UI', system-ui, -apple-system, Roboto, Arial, sans-serif"
MONO = "'JetBrains Mono', 'Fira Code', 'Cascadia Code', Consolas, 'SF Mono', Menlo, monospace"

CSS = f"""
<style>
html, body, .stApp, [data-testid="stAppViewContainer"] {{ background: {VOID}; color: {WHITE}; font-family: {SANS}; }}
/* a violet glow behind the top of each page, under a thin red to blue line */
[data-testid="stAppViewContainer"]::before {{ content: ""; position: fixed; inset: 0 0 auto 0; height: 340px; pointer-events: none; z-index: 0;
  background: radial-gradient(ellipse 60% 100% at 50% 0%, rgba(107,56,251,.28), transparent 70%);
  -webkit-mask-image: linear-gradient(to bottom, #000, transparent); mask-image: linear-gradient(to bottom, #000, transparent); }}
[data-testid="stAppViewContainer"]::after {{ content: ""; position: fixed; inset: 0 0 auto 0; height: 3px; pointer-events: none; z-index: 1000000;
  background: linear-gradient(90deg, {SITE_RED}, {VIOLET} 50%, {SITE_BLUE}); box-shadow: 0 0 18px rgba(0,115,255,.45); }}
[data-testid="stMain"], [data-testid="stMainBlockContainer"] {{ position: relative; z-index: 1; }}
[data-testid="stHeader"] {{ background: transparent; }}
/* Streamlit's own menu and Deploy button are hidden; the toolbar itself stays, because it holds the button that
   reopens a collapsed sidebar */
[data-testid="stDecoration"], [data-testid="stStatusWidget"], [data-testid="stMainMenu"], #MainMenu, footer, .stDeployButton,
[data-testid="stAppDeployButton"], [data-testid="stToolbarActions"] {{ display: none !important; }}
[data-testid="stExpandSidebarButton"] {{ display: inline-flex !important; visibility: visible !important; color: {LILAC}; background: {SURFACE};
  border: 1px solid {LAVENDER}; border-radius: 8px; }}

h1, h2, h3, h4 {{ font-family: {SERIF} !important; font-weight: 600 !important; letter-spacing: .2px; color: {WHITE} !important; }}
h1 {{ font-size: 3rem !important; font-weight: 400 !important; text-transform: uppercase; letter-spacing: .06em !important; line-height: 1.1 !important;
  text-shadow: 0 0 34px rgba(107,56,251,.65); }}
h2, h3 {{ font-weight: 400 !important; letter-spacing: .04em !important; }}
p, li, label, [data-testid="stMarkdownContainer"] {{ font-family: {SANS}; }}
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p {{ color: {MIST} !important; }}

/* sidebar */
[data-testid="stSidebar"] {{ background: {SURFACE}; border-right: 1px solid {BORDER}; }}
[data-testid="stSidebarNav"] a {{ border-radius: 8px; color: {MIST}; }}
[data-testid="stSidebarNav"] a span {{ text-transform: uppercase; letter-spacing: .16em; font-size: .74rem; }}
[data-testid="stSidebarNav"] a span {{ display: inline-block; }}
[data-testid="stSidebarNav"] a span::first-letter {{ text-transform: uppercase; }}
[data-testid="InputInstructions"] {{ display: none !important; }}
[data-testid="stSidebarNav"] a[aria-current="page"] {{ background: rgba(107,56,251,.22); box-shadow: inset 3px 0 0 {VIOLET}; }}
[data-testid="stSidebarNav"] a[aria-current="page"] span {{ color: {WHITE}; }}

/* cards: metrics, expanders, chat bubbles, tables */
[data-testid="stMetric"] {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 14px; padding: 14px 18px; }}
[data-testid="stMetricLabel"] p {{ color: {MIST} !important; font-size: .74rem; text-transform: uppercase; letter-spacing: .5px; }}
[data-testid="stMetricLabel"], [data-testid="stMetricLabel"] * {{ white-space: normal !important; overflow: visible !important; text-overflow: clip !important; }}
[data-testid="stMetricValue"] {{ font-family: {SERIF}; color: {WHITE}; text-shadow: 0 0 22px rgba(183,156,255,.55); }}
[data-testid="stExpander"] details {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 14px; }}
[data-testid="stExpander"] summary {{ color: {LAVENDER}; }}
[data-testid="stChatMessage"] {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 16px; }}
[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {{ background: rgba(107,56,251,.14); border-color: {VIOLET}; }}
[data-testid="stChatInput"] > div {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 14px; }}
[data-testid="stChatInput"] > div:focus-within {{ border-color: {VIOLET}; box-shadow: 0 0 18px rgba(107,56,251,.5); }}
[data-testid="stBottomBlockContainer"], [data-testid="stBottom"] > div {{ background: {VOID}; }}
[data-testid="stDataFrame"] {{ border: 1px solid {BORDER}; border-radius: 12px; overflow: hidden; }}
[data-testid="stPopover"] button, .stButton > button {{ background: {SURFACE}; color: {LILAC}; border: 1px solid {BORDER}; border-radius: 10px; }}
[data-testid="stPopover"] button:hover, .stButton > button:hover {{ border-color: {LAVENDER}; color: {WHITE}; }}
.stButton > button[kind="primary"], [data-testid="stBaseButton-primary"] {{ background: {VIOLET}; color: {WHITE}; border: 1px solid {LAVENDER};
  box-shadow: 0 0 22px rgba(107,56,251,.65); font-weight: 600; }}
/* the main action of a page: the site's red to blue gradient, in small spaced capitals */
.stButton > button[kind="primary"], [data-testid="stBaseButton-primary"] {{ background: linear-gradient(135deg, {SITE_RED}, {SITE_BLUE}); border: 0;
  border-radius: 12px; box-shadow: 0 0 24px rgba(0,115,255,.35); }}
.stButton > button[kind="primary"] p, [data-testid="stBaseButton-primary"] p {{ text-transform: uppercase; letter-spacing: .18em; font-size: .78rem; }}
.stButton > button[kind="primary"]:hover, [data-testid="stBaseButton-primary"]:hover {{ color: {WHITE}; filter: brightness(1.12);
  box-shadow: 0 0 30px rgba(0,115,255,.55); }}
[data-baseweb="select"] > div, textarea, input {{ background: {SURFACE} !important; border-color: {BORDER} !important; color: {WHITE} !important; }}

/* code and SQL */
code, pre, [data-testid="stCode"] *, [data-testid="stText"] {{ font-family: {MONO} !important; }}
[data-testid="stCode"], [data-testid="stCode"] pre {{ background: {SURFACE} !important; border-radius: 12px; }}
[data-testid="stCode"] {{ border: 1px solid {BORDER}; }}
[data-testid="stCode"] code, [data-testid="stCode"] code span {{ color: {LILAC} !important; }}
p code, li code {{ background: {SURFACE}; color: {LILAC}; border: 1px solid {BORDER}; border-radius: 6px; }}

/* tabs */
[data-baseweb="tab-list"] {{ gap: 6px; border-bottom: 1px solid {BORDER}; }}
[data-baseweb="tab"] {{ color: {MIST}; }}
[data-baseweb="tab"] p, [data-testid="stTab"] p {{ text-transform: uppercase; letter-spacing: .16em; font-size: .76rem; }}
[data-testid="stTab"] {{ color: {MIST}; }}
[data-testid="stTab"][aria-selected="true"] {{ color: {WHITE}; }}
[data-baseweb="tab"][aria-selected="true"] {{ color: {WHITE}; }}
[data-baseweb="tab-highlight"] {{ background: linear-gradient(90deg, {SITE_RED}, {SITE_BLUE}); box-shadow: 0 0 12px {VIOLET}; }}

/* verdict boxes: red stays the colour of a block */
[data-testid="stAlert"] {{ border-radius: 12px; }}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"]) {{ background: rgba(255,77,94,.13); border: 1px solid {RED}; color: #FFD9DD; }}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentSuccess"]) {{ background: rgba(31,184,137,.12); border: 1px solid {GREEN}; color: #D5F7EA; }}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentInfo"]) {{ background: rgba(107,56,251,.14); border: 1px solid {VIOLET}; color: {LILAC}; }}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentWarning"]) {{ background: rgba(255,196,87,.10); border: 1px solid #FFC457; color: #FFE9BF; }}
[data-testid="stProgress"] > div > div > div > div {{ background: linear-gradient(90deg, {VIOLET}, {LAVENDER}); box-shadow: 0 0 14px {VIOLET}; }}

/* the one headline figure of a page */
.mnt-pill {{ display: inline-block; background: {LILAC}; color: {INK}; font-family: {SANS}; font-weight: 700; letter-spacing: .3px;
  padding: 6px 16px; border-radius: 6px; margin: 2px 0 14px 0; }}
.mnt-kicker {{ display: inline-block; color: {LILAC}; font-family: {SANS}; font-size: .74rem; letter-spacing: .3em; text-transform: uppercase;
  border: 1px solid {BORDER}; border-radius: 9999px; padding: 5px 16px 5px 18px; background: rgba(18,13,36,.6); }}

/* animated backdrop: a fixed layer behind the content. Only transform and opacity move, nothing is blurred. */
.mnt-bg {{ position: fixed; inset: 0; z-index: -1; pointer-events: none; overflow: hidden;
  background: radial-gradient(rgba(255,255,255,.07) 1.5px, transparent 0) 0 0 / 40px 40px,
              radial-gradient(rgba(0,115,255,.16) 2px, transparent 0) 20px 20px / 140px 140px; }}
.mnt-bg .floor {{ position: absolute; left: -25%; right: -25%; bottom: 0; height: 46vh; transform-origin: 50% 100%;
  transform: perspective(700px) rotateX(62deg);
  background: linear-gradient(rgba(107,56,251,.16) 1px, transparent 1px) 0 0 / 100% 46px,
              linear-gradient(90deg, rgba(107,56,251,.16) 1px, transparent 1px) 0 0 / 46px 100%;
  -webkit-mask-image: linear-gradient(to top, #000 10%, transparent 92%); mask-image: linear-gradient(to top, #000 10%, transparent 92%); }}
.mnt-bg .aura {{ position: absolute; left: 30%; bottom: -34vh; width: 70vw; height: 70vh; opacity: .5; will-change: transform;
  background: radial-gradient(closest-side, rgba(107,56,251,.38), rgba(107,56,251,.10) 55%, transparent 100%);
  animation: mnt-drift 38s ease-in-out infinite alternate; }}
.mnt-bg i {{ position: absolute; bottom: 4vh; width: 5px; height: 5px; border-radius: 50%; background: {LAVENDER}; opacity: 0;
  will-change: transform, opacity; animation: mnt-rise 14s linear infinite; }}
.mnt-bg i::after {{ content: ""; position: absolute; left: 2px; top: 5px; width: 1px; height: 70px;
  background: linear-gradient({LAVENDER}, transparent); opacity: .5; }}
.mnt-bg i:nth-child(3) {{ left: 38%; animation-duration: 15s; animation-delay: -2s; }}
.mnt-bg i:nth-child(4) {{ left: 49%; animation-duration: 19s; animation-delay: -9s; }}
.mnt-bg i:nth-child(5) {{ left: 58%; animation-duration: 13s; animation-delay: -5s; }}
.mnt-bg i:nth-child(6) {{ left: 67%; animation-duration: 21s; animation-delay: -14s; }}
.mnt-bg i:nth-child(7) {{ left: 76%; animation-duration: 16s; animation-delay: -7s; }}
.mnt-bg i:nth-child(8) {{ left: 86%; animation-duration: 18s; animation-delay: -11s; }}
.mnt-bg i:nth-child(9) {{ left: 94%; animation-duration: 23s; animation-delay: -3s; }}
@keyframes mnt-drift {{ from {{ transform: translate3d(-22vw, 0, 0) scale(1); }} to {{ transform: translate3d(14vw, -6vh, 0) scale(1.15); }} }}
@keyframes mnt-rise {{ 0% {{ transform: translate3d(0, 0, 0); opacity: 0; }} 12% {{ opacity: .75; }} 80% {{ opacity: .35; }}
  100% {{ transform: translate3d(0, -62vh, 0); opacity: 0; }} }}
@media (prefers-reduced-motion: reduce) {{ .mnt-bg .aura, .mnt-bg i {{ animation: none; }} .mnt-bg i {{ display: none; }} }}
</style>
<div class="mnt-bg" aria-hidden="true"><div class="floor"></div><div class="aura"></div><i></i><i></i><i></i><i></i><i></i><i></i><i></i></div>
"""


def _plotly() -> None:
    """Dark charts without white boxes: the baseline in grey-violet, the highlighted series in electric violet."""
    font = dict(family="Inter, 'Segoe UI', Arial, sans-serif", color=WHITE)
    axis = dict(gridcolor=BORDER, zerolinecolor=BORDER, linecolor=BORDER, tickfont=dict(color=MIST), title=dict(font=dict(color=MIST)))
    pio.templates["mnt"] = go.layout.Template(layout=dict(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", font=font, title=dict(font=dict(color=WHITE, size=18)),
        colorway=[LAVENDER, VIOLET, BASELINE, GREEN, RED, "#FFC457", LILAC, "#4CC9F0"], xaxis=axis, yaxis=axis,
        legend=dict(font=dict(color=MIST), bgcolor="rgba(0,0,0,0)"),
        colorscale=dict(sequential=[[0, SURFACE], [0.5, VIOLET], [1, LILAC]])))
    pio.templates.default = "mnt"


def apply() -> None:
    _plotly()
    st.markdown(CSS, unsafe_allow_html=True)


def kicker(text: str) -> None:
    """Small spaced label above a page title."""
    st.markdown(f'<div class="mnt-kicker">{text}</div>', unsafe_allow_html=True)


def pill(text: str) -> None:
    """Pale pill for the single headline figure of a page (text is fixed by the page, never user input)."""
    st.markdown(f'<span class="mnt-pill">{text}</span>', unsafe_allow_html=True)
