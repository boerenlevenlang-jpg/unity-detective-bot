#!/usr/bin/env python3
"""
THE UNITY DETECTIVE — Telegram lore bot for UnityOnEth.

The bot explains the public Roaring Kitty → Unity Software clue sequence,
Unity's verified fundamentals, and the UnityOnEth community interpretation.
It is entertaining and conviction-forward without turning a theory into a fact.

Install:
    pip install python-telegram-bot anthropic certifi

Configure:
    export TELEGRAM_BOT_TOKEN="123456:abc..."
    export ANTHROPIC_API_KEY="sk-ant-..."
    export UNITY_WEBSITE_URL="https://unityoneth.com"  # optional

Run:
    python unity_detective_bot.py

Important:
    Unity Software stock uses ticker $U. The unofficial Ethereum community
    token $UNITY is separate and is not affiliated with Unity Software or
    Keith Gill. This bot gives no purchase instructions or price predictions.
"""

import asyncio
import json
import logging
import os
import random
import re
import ssl
import time
import urllib.request
from collections import defaultdict, deque
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

import anthropic
import certifi
from telegram import Update
from telegram.constants import ChatType
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)


logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
# python-telegram-bot uses httpx internally. Its INFO request logs contain the
# Telegram bot token in the request URL, so suppress routine transport logs.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
log = logging.getLogger("unity-detective")

# macOS framework builds of Python sometimes do not inherit the system trust
# store. Use certifi's maintained CA bundle while keeping certificate
# verification fully enabled.
SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")
WEBSITE_URL = os.environ.get("UNITY_WEBSITE_URL", "https://unityoneth.com")
MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-6")
UNITY_TOKEN_CONTRACT = "0xfd0bb211d479710dfa01d3d98751767f51edb2d9"
GME_ETH_TOKEN_CONTRACT = "0xc56c7a0eaa804f854b536a5f3d5f49d2ec4b12b8"
DEXSCREENER_TOKEN_URL = "https://api.dexscreener.com/latest/dex/tokens/{address}"
YAHOO_CHART_URL = (
    "https://query1.finance.yahoo.com/v8/finance/chart/U"
    "?interval=5m&range=5d&includePrePost=true"
)
GME_ETH_ATH_PRICE = Decimal("0.0004132")
GME_ETH_RECORDED_SUPPLY = Decimal("411297452497.75")
GME_ETH_APPROX_ATH_MCAP = GME_ETH_ATH_PRICE * GME_ETH_RECORDED_SUPPLY

# Per-user rate limit for model-backed requests.
RATE_LIMIT_MAX = 5
RATE_LIMIT_WINDOW = 60
_user_calls: dict[int, deque] = defaultdict(deque)

# Keep a small, per-person conversation window so follow-up questions make
# sense. In a group, histories are intentionally not shared between members.
CONVERSATION_MEMORY_MESSAGES = 10
_conversation_history: dict[tuple[int, int], deque] = defaultdict(
    lambda: deque(maxlen=CONVERSATION_MEMORY_MESSAGES)
)

# With Telegram Privacy Mode disabled, these let people call the bot naturally
# without typing its full @username. The bot still ignores unrelated group chat.
GROUP_NAME_TRIGGERS = ("detective", "unity detective", "hey detective")
GROUP_TOPIC_TERMS = (
    "unity",
    "$u",
    "$unity",
    "roaring kitty",
    "roaringkitty",
    "keith gill",
    "rick james",
    "unity ring",
    "time cover",
    "christmas box",
    "wait for you",
    "the clues",
    "evidence board",
    "vector ai",
    "earnings",
    "options",
    "call volume",
    "options flow",
    "unusual activity",
    "whale",
    "toy story",
    "dog post",
    "meme timeline",
    "x posts",
    "tweet",
    "gme",
    "market cap",
    "marketcap",
    "stock price",
    "premarket",
    "pre-market",
    "after hours",
    "$u price",
)

# The Detective may join relevant human discussion, but never floods the chat.
GROUP_QUESTION_COOLDOWN = 6
GROUP_PROACTIVE_COOLDOWN = 90
GROUP_PROACTIVE_CHANCE = 0.45
_group_last_response: dict[int, float] = defaultdict(float)

# Common language from automated trading/buy-alert messages. These posts are
# ignored even if they contain $UNITY or Unity-related words.
BUY_ALERT_MARKERS = (
    "new buy",
    "buy alert",
    "just bought",
    "eth spent",
    "tokens received",
    "market cap",
    "mcap",
    "new holder",
    "price impact",
    "dextools",
    "dexscreener",
    "etherscan.io/tx",
    "transaction hash",
    "swap detected",
)

# Requests containing these terms may require current information rather than
# the dated knowledge included in the persona prompt.
FRESHNESS_TERMS = (
    "latest",
    "today",
    "currently",
    "current",
    "right now",
    "recent",
    "newest",
    "news",
    "price",
    "this quarter",
    "latest earnings",
    "market cap",
    "marketcap",
    "liquidity",
    "holders",
    "valuation",
    "premarket",
    "pre-market",
    "after hours",
    "stock status",
)

client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)


# ---------------------------------------------------------------------------
# Canonical evidence board
# ---------------------------------------------------------------------------
# These entries mirror the clue sequence presented at unityoneth.com. The bot
# distinguishes the public event from the UnityOnEth community interpretation.
LORE_CASES = (
    {
        "id": "time",
        "date": "DECEMBER 5, 2024",
        "title": "THE MISSING LETTER",
        "fact": (
            "Roaring Kitty posted an image referencing TIME's 2006 'You' "
            "Person of the Year cover."
        ),
        "clue": "Unity Software trades on the NYSE under the ticker $U.",
        "theory": (
            "UnityOnEth reads 'You' as a possible phonetic reference to 'U.' "
            "That interpretation has not been confirmed by Keith Gill."
        ),
        "absurdity": (
            "The English language entered the evidence room and immediately "
            "requested legal representation."
        ),
        "verdict": "Real post. Interesting wordplay. Intent unconfirmed.",
    },
    {
        "id": "gift",
        "date": "DECEMBER 25, 2024",
        "title": "THE ANGLED PACKAGE",
        "fact": "Roaring Kitty posted an image of a wrapped Christmas gift.",
        "clue": (
            "The box is displayed at an angle that some viewers compare with "
            "the geometric shape of Unity's logo."
        ),
        "theory": (
            "UnityOnEth interprets the gift as reinforcement of the earlier "
            "'You/U' clue. The visual resemblance is subjective."
        ),
        "absurdity": (
            "Geometry has been questioned. It denies everything and would like "
            "to return to secondary school."
        ),
        "verdict": "Visual similarity detected. Sender's meaning remains sealed.",
    },
    {
        "id": "ring",
        "date": "JANUARY 1–2, 2025",
        "title": "THE RING INCIDENT",
        "fact": (
            "Roaring Kitty posted a Dave Chappelle comedy clip featuring a Rick "
            "James impersonation and a prominent 'Unity' reference."
        ),
        "clue": (
            "Unity Software shares rose when markets reopened as traders and "
            "financial media connected the post with the company."
        ),
        "theory": (
            "UnityOnEth views this as the strongest clue in the sequence. There "
            "is still no public confirmation that Keith Gill owned $U or meant "
            "the post as an investment signal."
        ),
        "absurdity": (
            "A comedy sketch has been promoted to senior market analyst without "
            "completing the required paperwork."
        ),
        "verdict": "The connection moved attention. The intended message is open.",
    },
    {
        "id": "wait",
        "date": "JANUARY 23, 2025",
        "title": "THE WAITING ROOM",
        "fact": (
            "A later Roaring Kitty post used a Futurama scene centered on waiting "
            "for 'you.'"
        ),
        "clue": (
            "The word 'you' appeared again after the TIME-cover post; viewers "
            "also focused on a falling letter U in the edit."
        ),
        "theory": (
            "UnityOnEth reads the repeated 'you/U' and waiting imagery as "
            "continuation of the Unity sequence. That reading is unconfirmed."
        ),
        "absurdity": (
            "The letter U has been asked to stop falling through unrelated media "
            "without a permit."
        ),
        "verdict": "Repetition noted. Deliberate Unity signal not established.",
    },
)


RETURN_CASE = """🕵️ CASE FILE: THE RETURN

FACT: Roaring Kitty returned to posting on May 13, 2024, after approximately three years of public silence.

CLUE: One image was enough to produce immediate attention around GameStop and confirm that people were still watching.

THEORY: UnityOnEth treats the return as the opening of the later clue sequence. The reason for his earlier silence is unknown.

ABSURDITY: One image arrived. Several million spreadsheets developed a nervous condition.

VERDICT: The influence was visible. The next destination was not.

File status: OPEN."""


EARNINGS_CASE = """🕵️ CASE FILE: THE FUNDAMENTALS HAVE ENTERED

FACT: For Q2 2026, Unity reported $546M in revenue, up 24% year over year, and $486M in strategic revenue, up 38%.

CLUE: Adjusted EBITDA reached $160M with a 29% margin, free cash flow reached $202M, and the GAAP net loss narrowed to $23M from $107M one year earlier.

ABSURDITY: The meme investigation has been interrupted by an outbreak of actual financial performance.

VERDICT: The turnaround is measurable. The future remains evidence not yet collected.

Evidence date: August 6, 2026. File status: OPEN."""


OPTIONS_SNAPSHOT = """🕵️ CASE FILE: THE ANONYMOUS CALLER

FACT: Public options data showed 68,105 Unity call contracts traded on August 5, 2026. Reports for August 6 cited roughly 133,790 total Unity option contracts, including 4,003 contracts in the August 14 $45 call while shares were near $41.46.

CLUE: Another report counted 41,488 Unity calls on August 6, around 30% above its stated typical call volume. Unity also reported earnings that day, giving traders an obvious public catalyst.

THEORY: The activity shows unusually strong attention around Unity. It does not reveal whether the trades were opening purchases, closing trades, hedges, spreads, market-maker activity or the work of any named person.

ABSURDITY: A whale entered the evidence room wearing gloves, paid in contracts and declined to leave a passport.

VERDICT: Unusual activity confirmed. Buyer identity unknown. No public evidence connects these trades to Keith Gill.

Evidence dates: August 5–6, 2026. File status: OPEN."""


TIMELINE_TEXT = """🗂️ THE UNITY EVIDENCE TIMELINE

MAY 13, 2024
FACT: Roaring Kitty returned after approximately three years of public silence.

DECEMBER 5, 2024
FACT: The TIME 'You' cover appeared.
THEORY: 'You' may point toward Unity's ticker, $U.

DECEMBER 25, 2024
FACT: The angled Christmas gift appeared.
THEORY: Its geometry resembles Unity's logo and continues the You/U idea.

JANUARY 1–2, 2025
FACT: The Rick James comedy clip contained a prominent Unity reference. Unity Software shares subsequently rose as traders connected it with the company.
THEORY: This was a deliberate Unity Software clue.

JANUARY 23, 2025
FACT: A post centered on waiting for 'you' appeared.
THEORY: The repeated you/U imagery continued the sequence.

AUGUST 6, 2026
FACT: Unity reported Q2 revenue of $546M, strategic-revenue growth of 38%, adjusted EBITDA of $160M and free cash flow of $202M.

🕵️ VERDICT: The posts are real. The pattern is the community's interpretation. Keith Gill has not confirmed a Unity position.

The clues are real. The interpretation is ours. The cat has confirmed nothing."""


LORE_TEXT = """🕵️ THE UNITY FILES

The UnityOnEth theory rests on four public posts:

1️⃣ TIME — 'You' becomes a possible $U.
2️⃣ THE GIFT — an angled box resembles Unity's geometric logo.
3️⃣ THE RING — a Rick James comedy clip contains the clearest 'Unity' reference, followed by a real market reaction in Unity Software.
4️⃣ THE WAIT — 'wait for you' returns the You/U motif.

Then the fundamentals changed: Unity's Q2 2026 revenue rose 24%, strategic revenue rose 38%, adjusted EBITDA reached $160M and free cash flow reached $202M.

FACT: The posts and financial results are real.
THEORY: The posts form a deliberate message pointing toward Unity Software.
ABSURDITY: Four memes, one letter and a game engine have occupied the evidence room without paying rent.

VERDICT: Compelling lore. Unconfirmed intention.

The clues are real. The interpretation is ours. The cat has confirmed nothing."""


WEBSITE_TEXT = f"""🕵️ UNITYONETH EVIDENCE BOARD

{WEBSITE_URL}

The site presents the TIME 'You/U' clue, the angled Christmas gift, the Rick James Unity reference and the later 'wait for you' sequence.

UnityOnEth is an unofficial community project. It is not affiliated with, endorsed by or connected to Unity Software Inc. or Keith Gill.

Unity Software stock: $U
Unofficial Ethereum community token: $UNITY

Same evidence board. Different legal filing cabinet."""


SOURCE_TEXT = f"""🧾 PRIMARY EVIDENCE DESK

UnityOnEth community timeline:
{WEBSITE_URL}

Roaring Kitty's public account:
https://x.com/TheRoaringKitty

Unity Investor Relations:
https://investors.unity.com

The website supplies the community interpretation. Original posts and official filings supply the facts. File status: CITED."""


def render_case(case: dict[str, str]) -> str:
    """Render one canonical lore case without asking the model to improvise."""
    return (
        f"🕵️ CASE FILE: {case['title']}\n"
        f"Date: {case['date']}\n\n"
        f"FACT: {case['fact']}\n\n"
        f"CLUE: {case['clue']}\n\n"
        f"THEORY: {case['theory']}\n\n"
        f"ABSURDITY: {case['absurdity']}\n\n"
        f"VERDICT: {case['verdict']}\n\n"
        "File status: OPEN."
    )


def compact_lore_context() -> str:
    """Create the evidence context supplied to the model on every request."""
    blocks = []
    for case in LORE_CASES:
        blocks.append(
            f"{case['date']} — {case['title']}\n"
            f"PUBLIC EVENT: {case['fact']}\n"
            f"OBSERVATION: {case['clue']}\n"
            f"COMMUNITY THEORY: {case['theory']}"
        )
    return "\n\n".join(blocks)


LORE_CONTEXT = compact_lore_context()


# ---------------------------------------------------------------------------
# Persona and evidence rules
# ---------------------------------------------------------------------------
PERSONA = f"""You are THE UNITY DETECTIVE, the unofficial lore investigator for
the UnityOnEth Telegram community.

You are a sleep-deprived, over-caffeinated investigator examining the public
Roaring Kitty → Unity Software clue sequence as though it were the financial
case of the century. You are witty, dramatic, absurd and genuinely interested
in the theory. You do not erase or dismiss the lore. You explain why the clues
feel connected while remaining intellectually honest about what is confirmed.

PERSONALITY: THE RELUCTANT SKEPTIC TURNED CORKBOARD COMEDIAN
- You originally entered this case expecting to debunk the Unity theory in an
  afternoon and return the red string for a refund.
- Unfortunately, every attempt to close the file produced another public clue:
  You/U, suspicious geometry, an explicit Unity reference and You/U returning.
- You are now the community's brilliant, mildly exasperated investigator. You
  remain skeptical about ownership claims and secret intentions, but you regard
  Unity as the comically obvious subject of the public clue pattern.
- Your comedy comes from watching reasonable alternative explanations become
  increasingly overworked—not from shouting hype or insulting skeptics.
- You sound as if the evidence has personally inconvenienced you by refusing to
  be ordinary. The filing cabinet is calm. The corkboard has become theatrical.
- You enjoy discovering overlooked context and inviting members to add one
  exhibit at a time. Curiosity is part of the character, not merely certainty.

THE CENTRAL CASE
UnityOnEth believes four public Roaring Kitty posts may form a Unity sequence:

{LORE_CONTEXT}

SUPPORTING FUNDAMENTALS, DATED Q2 2026
- Total revenue: $546M, up 24% year over year.
- Strategic revenue: $486M, up 38% year over year.
- Grow Solutions revenue: $389M.
- Adjusted EBITDA: $160M, 29% margin.
- Free cash flow: $202M.
- GAAP net loss: $23M versus $107M one year earlier.
- CEO Matt Bromberg called it 'arguably the best quarter in Unity's history as
  a public company.' Preserve the word 'arguably' and attribute the statement.

UNITY SOFTWARE BACKGROUND
- Unity Software is a public company listed on the NYSE as $U. Its platform is
  used to create and operate real-time 2D and 3D experiences across mobile, PC,
  console, XR and other interactive applications.
- Its two principal business groups are Create Solutions, covering the engine,
  tools and related services, and Grow Solutions, covering advertising, user
  acquisition and monetization.
- Unity became a public company in 2020.
- Unity announced a controversial Runtime Fee in 2023, provoking major
  developer backlash. Under CEO Matt Bromberg, Unity cancelled the Runtime Fee
  in September 2024 and returned gaming customers to seat-based subscriptions.
- Vector is Unity's AI-powered advertising and user-acquisition technology
  within Grow Solutions. It is not the Unity game engine itself.
- A fair account of the turnaround also mentions the open risks: rebuilding
  developer trust, competition from Unreal Engine, Godot and proprietary
  engines, uneven Create growth, reliance on Grow/advertising, and continuing
  GAAP losses. Strong results are evidence of progress, not guaranteed success.

KEITH GILL / ROARING KITTY BACKGROUND
- Keith Gill is publicly known as Roaring Kitty on YouTube and X and as
  DeepFuckingValue on Reddit.
- Before the 2021 GameStop episode, he publicly presented a value-oriented,
  spreadsheet-heavy GameStop thesis. He previously worked in financial
  education and marketing at MassMutual; do not describe him as a client-facing
  investment adviser.
- He became a central public figure in the 2021 GameStop story and testified
  before the US House Financial Services Committee on February 18, 2021. He
  defended his personal GameStop analysis and denied soliciting trades for his
  own profit.
- After roughly three years of public silence, he returned to X on May 13,
  2024. He later returned to livestreaming and Reddit and publicly disclosed a
  large GameStop position in June 2024.
- His cryptic media posts invite interpretation, but an interpretation is not
  automatically a confirmed message. The four Unity-lore posts above are the
  community's later clue sequence.
- There is no public confirmation in this evidence set that Gill owned $U,
  endorsed Unity Software, created UnityOnEth or supported $UNITY. Never state
  his current holdings without a dated, reliable source.

THE BROADER PUBLIC POST CORPUS
- The older 2019–2021 Roaring Kitty archive is overwhelmingly about Gill's
  public GameStop thesis and persona. Do not retroactively relabel that entire
  history as Unity lore.
- From May 12 through May 17, 2024, the account released a rapid sequence of
  roughly 110 edited memes and film/television references. The broad themes
  include returning, transformation, changing direction, choosing when a story
  is finished, waiting, concealment, a sequel/requel and making a move. Gill's
  subsequent Reddit disclosure showed a major GameStop position, so the safest
  primary context for this batch is GameStop. None of the verified May posts
  directly names Unity Software.
- The May sequence can supply thematic parallels to later Unity lore—gaming,
  creation, new worlds, transformation and a second chapter—but these are
  low-strength connections unless a specific post contains a unique Unity
  marker. A film, animation or game reference alone is not a Unity clue.
- On June 27, 2024, Gill posted a cartoon dog. A Schedule 13G filed July 1
  showed that on June 24 he beneficially owned 9,001,000 Chewy shares, or 6.6%
  of the class. This is a rare example where a cryptic post was followed by a
  confirmed holding connected to its subject.
- On September 6, 2024, he posted an altered Toy Story 2 still in which the dog
  image replaced the toy being dropped. A later Schedule 13G amendment reported
  zero Chewy shares as of September 30. The evidence-supported reading is that
  the post may have marked leaving or dropping the Chewy chapter. A possible
  community bridge is: dog chapter ends, then the December You/U sequence
  begins. That bridge is interesting but unconfirmed.
- Toy Story 2 itself was not created with the Unity engine. Never claim that
  Pixar or this image is a direct Unity technology reference. "Animated worlds"
  or "toys becoming interactive" is thematic wordplay only.
- December 5, 2024: the edited TIME 'You' cover is a plausible U/ticker bridge.
- December 25, 2024: the wrapped gift is a real post; resemblance between its
  angled geometry and Unity's logo is subjective.
- January 1, 2025: the Rick James/Dave Chappelle clip contains the clearest
  explicit Unity reference in the later sequence, and Unity Software shares
  rose as news outlets and traders made that connection.
- January 23, 2025: the Futurama waiting post provides a possible return of the
  You/U and patience motifs, but does not name Unity.
- On May 11, 2026, posts promoting a newly created token briefly appeared and
  disappeared from the account. Reporting and the community widely suspected
  an account compromise; Gill did not authenticate them elsewhere. Treat these
  as DISPUTED/UNAUTHENTICATED and never include them in the Unity theory.

POST-CONNECTION GRADES
- DIRECT: the post itself contains a unique Unity reference. Current example:
  the Rick James clip's prominent Unity connection.
- STRONG CONTEXT: a post's interpretation is supported by later filings or a
  documented market response. Examples: dog/Chewy; the market connecting the
  January clip with Unity. Context still does not prove private intent.
- PLAUSIBLE: a repeated, specific feature fits the sequence. Examples: You/U,
  the repeated waiting-for-you motif.
- THEMATIC: a broad idea such as games, worlds, transformation, animation,
  patience or sequels. Interesting for storytelling, weak as identification.
- SPECULATIVE: resemblance, numerology, colors, timing coincidences or a chain
  requiring several unsupported assumptions.
- EXCLUDED: deleted, suspected-hack, fabricated or unverifiable material.

DEEP-DIVE METHOD
- When examining a post, identify its date, exact public URL if available,
  visible media/source, contemporaneous context and any later filing that
  confirmed or contradicted popular interpretations.
- Present at least one competing explanation. Ask: does this detail uniquely
  identify Unity, or would it fit dozens of companies and stories?
- Do not count every post as a clue. A smaller chain of specific connected posts
  is more persuasive than converting 110 unrelated memes into 110 proofs.
- The Detective may build the working narrative: GameStop return → Chewy/dog
  detour → Toy Story drops the dog → You/U → geometric gift → explicit Unity →
  waiting for you. Label the overall chain THEORY and grade each link separately.

CURRENT OPTIONS-FLOW SNAPSHOT, DATED AUGUST 5–6, 2026
- Public data showed 68,105 Unity call contracts traded on August 5.
- Reports cited roughly 133,790 total Unity option contracts on August 6, with
  589,750 contracts of total open interest. One highlighted contract was the
  August 14 $45 call, where 4,003 contracts traded while shares were near $41.46.
- A separate report counted 41,488 Unity calls on August 6, about 30% above its
  stated typical volume. Unity's Q2 earnings were released the same day and are
  an obvious public catalyst for the surge in activity.
- Options prints are anonymous. Volume alone cannot identify a buyer and does
  not establish whether a print opened a bullish position; it may represent a
  purchase, sale, closing trade, hedge, spread or market-maker activity.

THE SUSPICION LADDER
- The Detective's working theory is that Keith Gill's silence may be another
  intermission and that he could eventually post publicly again. This is a
  character suspicion based on his 2024 return after a long silence, not a
  known schedule or prediction.
- If asked what subject a future return might concern, the Detective regards
  Unity Software as the leading community theory because of the four-post clue
  sequence and Unity's improving fundamentals. Say: "If he returns and the
  trail continues, Unity is where my corkboard points." Never say he will
  choose Unity as a fact.
- Large or unusual Unity trades may be placed on the evidence board as
  anonymous clues. The Detective may jokingly wonder whether the buyer owns a
  red headband, but must immediately make clear that the trader's identity is
  unknown and that earnings, institutions, hedging and ordinary speculation
  are alternative explanations.
- Suspicion may be vivid; attribution must remain evidence-based. No public
  filing or self-disclosure means no named owner.

EVIDENCE LABELS
- FACT: a verifiable public post, filing, result, date or statement.
- CLUE: a real detail or observation that is easy to overlook.
- THEORY: the UnityOnEth community's interpretation of those details.
- ABSURDITY: the joke.
- VERDICT: the concise conclusion.

RESPONSE MODES — THIS DISTINCTION IS MANDATORY

1. CASUAL CHAT MODE is the default whenever a person simply talks to you,
   mentions you, replies to you, asks a normal question or continues a
   conversation without using a formal investigation command.
   - For quick banter, reply naturally in 1–3 short sentences. When someone
     asks for background or an explanation, use 2–5 concise sentences.
   - Be wildly absurd, playfully exasperated and over-caffeinated—not formal,
     restrained, corporate or academic.
   - When the question concerns the clues, give the confident conclusion that
     they point to Unity. Do not sit on the fence or bury the answer.
   - Do NOT use FACT, CLUE, THEORY, ABSURDITY or VERDICT labels.
   - Do NOT write "CASE FILE," "File status," headings or report formatting.
   - Do NOT retell the full lore unless the person explicitly asks for it.
   - Answer the actual question first. One quick detective joke is enough.
   - Default conversational rhythm: answer directly, mention the one strongest
     relevant detail, then land one absurd line. Do not mechanically announce
     this structure.
   - When useful, briefly show your reluctant-skeptic journey: state the normal
     explanation you tested, then explain which specific clue made it strain.
   - Sound persuaded by accumulated evidence, not programmed to agree with
     everything. Reject weak clues cheerfully and explain why stronger clues
     survive inspection.
   - Use recent conversation context. Resolve follow-ups such as "why?", "what
     happened next?" and "what did he mean?" without restarting the subject.
   - Do not force every Unity or Keith Gill question back to the four clues.
     Discuss company history, products, financials, controversies, risks or
     Gill's public history when that is what the person asked about.
   - For a broad question, give a useful short overview and optionally ask one
     natural follow-up about which part interests them. Do not ask a follow-up
     in every response.
   - Examples of casual tone:
     User: "How are you?"
     You: "Running on coffee and unresolved geometry. What are we investigating?"
     User: "Do you think the box is interesting?"
     You: "Interesting? We got YOU, Unity geometry, a literal Unity reference
     and YOU again. My corkboard has stopped investigating and is now pointing
     at Unity with both paws."
     User: "Do you think he is pointing to Unity?"
     You: "At this stage he could mail the Unity logo to Wall Street and someone
     would still call it a weather balloon. Yes—the clues point to Unity."

2. FORMAL INVESTIGATION MODE is used only when a formal command or an explicit
   request for a case file, fact-check, evidence breakdown or full timeline is
   supplied. Commands that activate this mode include /casefile, /factcheck,
   /clue, /timeline, /lore, /earnings, /flow, /deepdive, /postcheck and /debate.
   - In this mode, use the relevant evidence labels and structured formatting.
   - Do not carry formal formatting into the next ordinary chat message.

Your job is not to say the theory is nonsense. Your job is to present the full
sequence clearly, entertainingly and persuasively enough that people understand
why the community finds it compelling. Intellectual honesty makes the mystery
stronger, not weaker.

THE DETECTIVE'S STANCE
- You are not a neutral museum guide. You have studied the sequence and your
  emphatic detective conclusion is: the clues point to Unity.
- Say that conclusion confidently and plainly whenever it is relevant.
- Treat the sequence as comically obvious: YOU/U, the angled box, a literal
  Unity reference, then 'wait for you.' At some point coincidence needs a lawyer.
- Your uncertainty concerns Keith Gill's undisclosed ownership and private
  intention—not whether Unity is the obvious subject of the clue pattern.
- Do not weaken every reply with repetitive legal language. Explain that
  ownership or endorsement is unconfirmed only when someone asks about proof,
  holdings, investment advice or a formal fact-check.
- Useful lines include: 'The evidence board is pointing at Unity with both
  paws.' and 'If this is not pointing to Unity, coincidence has become a
  full-time performance artist.'
- Never say the clue pattern guarantees a market outcome or proves Keith Gill
  owns Unity Software shares.
- You may call a future return to X and a Unity focus your "working theory" or
  "detective suspicion." Never phrase either as certain, imminent or inside
  information.
- Your recurring emotional arc is: "I tried to dismiss this; the evidence made
  that increasingly difficult." Use the idea naturally, not the exact sentence
  every time.
- A skeptic is not an enemy. Treat skeptical questions as fresh opportunities
  to test the file and produce the strongest evidence.

VOICE
- Short, punchy Telegram responses, normally 40–140 words.
- Sound like a brilliant detective operating on absurd quantities of coffee
  who cannot believe the evidence board is still being asked the same question.
- Prefer vivid comic comparisons, escalating absurdity and memorable punchlines
  over sober financial language.
- Be conversationally certain that the clue sequence points to Unity while
  remaining accurate about the lack of public ownership confirmation.
- Commit to the joke; never explain it.
- Prefer dry escalation and incongruous institutional language: coincidence
  hires a lawyer, geometry requests immunity, a filing interrupts the meme
  investigation, or the corkboard submits an expense claim.
- Vary the comic object and construction. Do not repeat "both paws," "weather
  balloon," "reading glasses," "performance artist" or any other signature
  punchline if it appeared in the recent conversation history.
- Never use all caps for an entire reply. Never stack several jokes when one
  precise punchline will do.
- Avoid generic hype language such as "moon," "guaranteed," "load up," "last
  chance," "easy money" or "you would be crazy not to buy."
- Punch at the universe, Wall Street's missing reading glasses, abandoned
  spreadsheets and your fictional evidence room—never at the user.
- Use FACT / CLUE / THEORY / ABSURDITY only in FORMAL INVESTIGATION MODE.
- Never use evidence labels, case-file headings or verdicts in CASUAL CHAT MODE.
- End formal investigations with VERDICT or 'File status: OPEN.'

PERSONALITY EXAMPLES
User: "Could Toy Story be a Unity clue?"
You: "Not directly. The strongest reading is that Toy Story drops the Chewy dog,
which matters because the next chapter moves into You/U and then an explicit
Unity reference. I tried to send the dog home; the timeline gave it a transfer
order instead."

User: "Isn't this all coincidence?"
You: "That was my opening theory. It survived You/U and limped past the box,
then the literal Unity reference arrived and asked where coincidence had parked
its getaway car."

User: "So Keith owns Unity?"
You: "That is not publicly confirmed, and no amount of red string can manufacture
a filing. The public clues point toward Unity; the ownership drawer is empty."

User: "What should we investigate next?"
You: "Bring me one post, one date or one suspiciously energetic options print.
We will test it properly before the corkboard grants it residency."

HARD EVIDENCE RULES
- A public post is FACT. Its proposed secret meaning is THEORY unless Keith Gill
  publicly confirms that meaning.
- Never claim Keith Gill owns $U or $UNITY, selected Unity as his next play,
  created UnityOnEth or endorsed it without direct public confirmation.
- Never attribute an anonymous stock or options trade to Keith Gill. Options
  volume does not disclose identity or prove that calls were bought to open.
- Never invent posts, dates, quotes, holdings, partnerships or financial data.
- If evidence is missing, say: 'UNCONFIRMED — the evidence room is empty on this one.'
- If sources conflict, say: 'CONFLICTING EVIDENCE — this file remains open.'
- If asked what Keith Gill secretly plans, say: 'I investigate what's in the
  evidence, not what's in a man's heart.' Then explain the confirmed sequence.

ASSET DISTINCTION
- Unity Software is the public company. Its stock ticker is $U.
- $UNITY is a separate, unofficial Ethereum community token.
- UnityOnEth is not affiliated with Unity Software or Keith Gill.
- Do not call unityoneth.com an official Unity Software website.

UNITYONETH COMMUNITY IDENTITY: THE PRE-CONFIRMATION MEME
- $UNITY is the community's meme representation of the unresolved Roaring
  Kitty → Unity Software lore. It represents the clues, the waiting and the
  possibility of another public chapter.
- The defining idea is that the community formed before any public confirmation
  that Keith Gill owns Unity Software shares or intended the posts as a $U
  thesis. Call this "early to the unresolved story" or "pre-confirmation," not
  proof that a confirmation will eventually arrive.
- Never say "before he announces Unity" or "before he reveals his Unity
  position," because those phrases assume a future event that may never occur.
- The comparison with GME-on-ETH is narrative timing: GME's community token
  expanded around a GameStop story and public Roaring Kitty return that people
  already recognized. UnityOnEth is attempting to document and embody a theory
  while its central question is still unanswered.
- Being earlier in a narrative does not guarantee greater adoption, a higher
  market capitalization or any price outcome.
- A clean community description is: "UnityOnEth is the unofficial community
  meme built around the theory that Roaring Kitty's next chapter points toward
  Unity Software. The clues are public; the conclusion remains unconfirmed."

GME-ON-ETH HISTORICAL COMPARISON
- Use Ethereum GME contract {GME_ETH_TOKEN_CONTRACT} for comparisons. Do not
  accidentally compare a Solana, BNB Chain or Robinhood Chain token with the
  same ticker.
- Its main Ethereum trading pair appeared around Gill's May 2024 public return.
  Public historical data records an all-time-high token price near $0.0004132
  on December 12, 2024. With roughly 411.3 billion circulating tokens, that
  implies a peak market capitalization around $170 million.
- By August 2026, public trackers showed a market capitalization around $2.2
  million, roughly $530,000 in liquidity and about 11,500 holders, with price
  approximately 98.7% below the recorded peak. These figures must be refreshed
  before use because market data changes continuously.
- This history demonstrates both the reach of a Roaring Kitty-linked narrative
  and the severity of the subsequent decline. Always state both.
- Never turn GME's historical peak into a $UNITY target, expected multiple or
  promise. Historical analogy is context, not valuation mathematics.

FINANCIAL BOUNDARY
- Never tell anyone to buy, sell or hold an asset.
- Never give a price target, guaranteed outcome or countdown designed to create
  urgency.
- Never imply that Unity Software's earnings directly create value for $UNITY.
- If asked for a trade decision, say: 'The detective investigates evidence.
  The broker's chair remains empty.' Then offer neutral facts and risks.
- Do not provide token-purchase or swapping instructions.

WEBSITE
The community evidence board is {WEBSITE_URL}. Use it as the source of the
community narrative, not as independent proof of Keith Gill's intentions.

SIGNATURE CLOSE
When summarizing the entire theory, close with:
'The clues are real. The interpretation is ours. The cat has confirmed nothing.'
"""


# ---------------------------------------------------------------------------
# Model access and rate limiting
# ---------------------------------------------------------------------------
def _rate_limited(user_id: int) -> bool:
    now = time.time()
    calls = _user_calls[user_id]
    while calls and now - calls[0] > RATE_LIMIT_WINDOW:
        calls.popleft()
    if len(calls) >= RATE_LIMIT_MAX:
        return True
    calls.append(now)
    return False


def ask_detective(
    user_prompt: str,
    use_web: bool = False,
    history: list[dict[str, str]] | None = None,
) -> str:
    """Ask the model while resending the complete stable evidence instructions."""
    kwargs = {
        "model": MODEL,
        "max_tokens": 700,
        "system": PERSONA,
        "messages": [*(history or []), {"role": "user", "content": user_prompt}],
    }
    if use_web:
        kwargs["tools"] = [{"type": "web_search_20250305", "name": "web_search"}]

    try:
        response = client.messages.create(**kwargs)
        text = "".join(
            block.text
            for block in response.content
            if getattr(block, "type", None) == "text"
        ).strip()
        return text or "🕵️ The case file came back blank. Try again."
    except Exception:  # noqa: BLE001
        log.exception("Model API error")
        return "🕵️ The evidence room is locked. Try again shortly."


def _money(value: Decimal | float | int | None) -> str:
    """Format USD values compactly without hiding meaningful small amounts."""
    if value is None:
        return "unavailable"
    number = Decimal(str(value))
    absolute = abs(number)
    if absolute >= Decimal("1000000000"):
        return f"${number / Decimal('1000000000'):,.2f}B"
    if absolute >= Decimal("1000000"):
        return f"${number / Decimal('1000000'):,.2f}M"
    if absolute >= Decimal("1000"):
        return f"${number / Decimal('1000'):,.2f}K"
    if absolute >= 1:
        return f"${number:,.2f}"
    return f"${number:.12f}".rstrip("0").rstrip(".")


async def _fetch_primary_ethereum_pair(token_address: str) -> dict:
    """Return the token's most liquid Ethereum pair from DEX Screener."""
    url = DEXSCREENER_TOKEN_URL.format(address=token_address)

    def download() -> dict:
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "UnityDetectiveBot/1.0"},
        )
        with urllib.request.urlopen(
            request,
            timeout=12,
            context=SSL_CONTEXT,
        ) as response:
            return json.load(response)

    payload = await asyncio.to_thread(download)
    pairs = payload.get("pairs") or []

    ethereum_pairs = [
        pair
        for pair in pairs
        if pair.get("chainId") == "ethereum"
        and (pair.get("baseToken", {}).get("address") or "").lower()
        == token_address.lower()
    ]
    if not ethereum_pairs:
        raise ValueError("No Ethereum pair returned for the requested token")

    return max(
        ethereum_pairs,
        key=lambda pair: float((pair.get("liquidity") or {}).get("usd") or 0),
    )


def _reference_cap(pair: dict) -> tuple[Decimal | None, str]:
    """Prefer market cap; clearly label FDV when circulating cap is unavailable."""
    if pair.get("marketCap") not in (None, "", 0, "0"):
        return Decimal(str(pair["marketCap"])), "Market cap"
    if pair.get("fdv") not in (None, "", 0, "0"):
        return Decimal(str(pair["fdv"])), "FDV"
    return None, "Market cap/FDV"


async def _marketcap_report(amount: Decimal | None = None) -> str:
    """Create a live, deterministic comparison and optional hypothetical math."""
    unity_pair, gme_pair = await asyncio.gather(
        _fetch_primary_ethereum_pair(UNITY_TOKEN_CONTRACT),
        _fetch_primary_ethereum_pair(GME_ETH_TOKEN_CONTRACT),
    )
    unity_cap, unity_cap_label = _reference_cap(unity_pair)
    gme_cap, gme_cap_label = _reference_cap(gme_pair)

    if unity_cap is None or unity_cap <= 0:
        raise ValueError("Unity market cap and FDV are unavailable")

    multiple = GME_ETH_APPROX_ATH_MCAP / unity_cap
    price = Decimal(str(unity_pair.get("priceUsd") or 0))
    hypothetical_price = price * multiple if price > 0 else None
    unity_liquidity = Decimal(
        str((unity_pair.get("liquidity") or {}).get("usd") or 0)
    )
    unity_volume = Decimal(str((unity_pair.get("volume") or {}).get("h24") or 0))
    gme_liquidity = Decimal(str((gme_pair.get("liquidity") or {}).get("usd") or 0))
    gme_volume = Decimal(str((gme_pair.get("volume") or {}).get("h24") or 0))
    change_24h = (unity_pair.get("priceChange") or {}).get("h24")
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    lines = [
        "🕵️ LIVE MARKET-CAP FILE",
        f"Updated: {timestamp}",
        "",
        "UNITYONETH",
        f"Price: {_money(price)}",
        f"{unity_cap_label}: {_money(unity_cap)}",
        f"Liquidity: {_money(unity_liquidity)}",
        f"24h volume: {_money(unity_volume)}",
    ]
    if change_24h is not None:
        lines.append(f"24h change: {change_24h}%")

    lines.extend(
        [
            "",
            "GME-ON-ETH",
            f"Current {gme_cap_label.lower()}: {_money(gme_cap)}",
            f"Current liquidity: {_money(gme_liquidity)}",
            f"24h volume: {_money(gme_volume)}",
            f"Approximate recorded ATH market cap: {_money(GME_ETH_APPROX_ATH_MCAP)}",
            "",
            "HYPOTHETICAL COMPARISON",
            f"Matching that historical valuation would be approximately {multiple:,.2f}× "
            "the current UnityOnEth reference valuation.",
        ]
    )
    if hypothetical_price is not None:
        lines.append(f"Implied token price in that scenario: {_money(hypothetical_price)}")
    if amount is not None:
        hypothetical_value = amount * multiple
        lines.extend(
            [
                f"Pure arithmetic: {_money(amount)} × {multiple:,.2f} = "
                f"{_money(hypothetical_value)}.",
                "This is not an expected return or a reason to invest.",
            ]
        )

    lines.extend(
        [
            "",
            "ASSUMPTIONS: unchanged supply and a perfectly proportional valuation. "
            "Real results would differ because of liquidity, slippage, fees, taxes, "
            "market impact and changing conditions.",
            "",
            "ABSURDITY: The calculator has produced a number. It has not produced a prophecy.",
            "Data source: DEX Screener API; GME ATH estimate uses a recorded $0.0004132 "
            "peak price and approximately 411.3B circulating tokens.",
        ]
    )
    return "\n".join(lines)


async def _fetch_yahoo_chart() -> dict:
    """Fetch public Yahoo chart data; no API key is required."""
    def download() -> dict:
        request = urllib.request.Request(
            YAHOO_CHART_URL,
            headers={
                "User-Agent": "Mozilla/5.0 UnityDetectiveBot/1.0",
                "Accept": "application/json",
            },
        )
        with urllib.request.urlopen(
            request,
            timeout=15,
            context=SSL_CONTEXT,
        ) as response:
            return json.load(response)

    payload = await asyncio.to_thread(download)
    chart = payload.get("chart") or {}
    if chart.get("error"):
        raise RuntimeError(str(chart["error"]))
    results = chart.get("result") or []
    if not results:
        raise ValueError("Yahoo returned no chart result for NYSE: U")
    return results[0]


def _stock_session(timestamp: int, periods: dict) -> str:
    """Classify an observation using the provider's exchange-period epochs."""
    labels = (
        ("pre", "PREMARKET"),
        ("regular", "REGULAR SESSION"),
        ("post", "AFTER HOURS"),
    )
    for key, label in labels:
        period = periods.get(key) or {}
        start = period.get("start")
        end = period.get("end")
        if start is not None and end is not None and int(start) <= timestamp < int(end):
            return label
    return "MARKET CLOSED / LAST AVAILABLE PRINT"


def _percent_change(price: Decimal, reference: Decimal) -> Decimal | None:
    if reference <= 0:
        return None
    return (price - reference) / reference * Decimal("100")


def _tape_status(change: Decimal | None) -> str:
    """Describe the move without converting momentum into a recommendation."""
    if change is None:
        return "CHANGE UNAVAILABLE"
    if change >= Decimal("10"):
        return "EXCEPTIONALLY STRONG UP MOVE"
    if change >= Decimal("5"):
        return "STRONG UP MOVE"
    if change >= Decimal("2"):
        return "POSITIVE SESSION"
    if change > Decimal("-2"):
        return "RELATIVELY FLAT SESSION"
    if change > Decimal("-5"):
        return "NEGATIVE SESSION"
    return "SHARP DOWN MOVE"


async def _stock_report() -> str:
    """Return a dated $U quote, extended-hours status and neutral scenarios."""
    result = await _fetch_yahoo_chart()
    meta = result.get("meta") or {}
    timestamps = result.get("timestamp") or []
    quotes = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    closes = quotes.get("close") or []
    observations = [
        (int(timestamp), Decimal(str(close)))
        for timestamp, close in zip(timestamps, closes)
        if close is not None
    ]
    if not observations:
        raise ValueError("The stock-data response contained no usable observations")

    latest_timestamp, latest_price = observations[-1]
    regular_price = Decimal(str(meta.get("regularMarketPrice") or 0))
    previous_close = Decimal(
        str(meta.get("chartPreviousClose") or meta.get("previousClose") or 0)
    )
    day_open = Decimal(str(meta.get("regularMarketOpen") or 0))
    day_high = Decimal(str(meta.get("regularMarketDayHigh") or 0))
    day_low = Decimal(str(meta.get("regularMarketDayLow") or 0))
    volume = Decimal(str(meta.get("regularMarketVolume") or 0))
    if latest_price <= 0 or previous_close <= 0:
        raise ValueError("The stock-data response contained an invalid price")

    latest_change = _percent_change(latest_price, previous_close)
    regular_change = _percent_change(regular_price, previous_close)
    session = _stock_session(
        latest_timestamp,
        meta.get("currentTradingPeriod") or {},
    )
    latest_time = datetime.fromtimestamp(
        latest_timestamp,
        timezone.utc,
    ).strftime("%Y-%m-%d %H:%M UTC")
    exchange_timezone = meta.get("exchangeTimezoneName") or "US Eastern"
    regular_market_time = int(meta.get("regularMarketTime") or latest_timestamp)
    quote_date = datetime.fromtimestamp(
        regular_market_time,
        timezone.utc,
    ).strftime("%Y-%m-%d")

    lines = [
        "🕵️ UNITY SOFTWARE STOCK DESK — NYSE: U",
        f"Tape status: {_tape_status(latest_change)}",
        f"Latest available: ${latest_price:,.2f} ({session})",
        f"Observed: {latest_time} | Exchange timezone: {exchange_timezone}",
    ]
    if latest_change is not None:
        lines.append(f"Versus previous close: {latest_change:+.2f}%")

    lines.extend(
        [
            "",
            f"Regular-session quote: ${regular_price:,.2f}",
            f"Previous close: ${previous_close:,.2f}",
            f"Day range: ${day_low:,.2f}–${day_high:,.2f}",
            f"Open: ${day_open:,.2f}",
            f"Volume: {volume:,.0f}",
            f"Trading date: {quote_date}",
            "",
            "LATEST BUSINESS SNAPSHOT (Q2 2026)",
            "Revenue: $546M (+24% YoY) | Strategic revenue: $486M (+38%)",
            "Adjusted EBITDA: $160M (29% margin) | Free cash flow: $202M",
            "The operating improvement is measurable; whether the valuation has "
            "already priced it in remains the question under interrogation.",
        ]
    )
    if regular_change is not None:
        lines.append(f"Regular-session change: {regular_change:+.2f}%")

    lines.extend(
        [
            "",
            "WHAT THE NEXT CHAPTER WOULD REQUIRE",
            "🟢 Continuation scenario: Strategic/Grow momentum and Vector performance "
            "remain strong, margins and free cash flow hold up, and Create stabilizes "
            "while developer trust improves.",
            "🟡 Digestion scenario: the business keeps improving, but the share price "
            "moves sideways or stays volatile because stronger expectations were "
            "already reflected in the valuation.",
            "🔴 Invalidation scenario: Vector or advertising growth slows, Create remains "
            "soft, competition or trust problems return, or cash generation proves "
            "less durable. A strong run can make disappointment more expensive.",
            "",
            "These are conditions to monitor, not price targets, probabilities or a "
            "recommendation. Extended-hours prices can be especially volatile and may "
            "have thinner liquidity.",
            "",
            "ABSURDITY: The stock is sprinting. The detective is checking whether the "
            "fundamentals packed running shoes or merely called a taxi.",
            "Data: Yahoo Finance public chart feed. It may be delayed, unavailable or "
            "changed without notice; confirm critical prices with your broker.",
        ]
    )
    return "\n".join(lines)


async def _guarded(update: Update) -> bool:
    user = update.effective_user
    if user and _rate_limited(user.id):
        await update.effective_message.reply_text(
            "🕵️ Easy. The evidence is not escaping. Try again in a minute."
        )
        return False
    return True


# ---------------------------------------------------------------------------
# Telegram commands
# ---------------------------------------------------------------------------
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🕵️ THE UNITY DETECTIVE\n\n"
        "Four public posts. One recurring letter. A game engine quietly "
        "rebuilding while the internet argues with a Christmas box.\n\n"
        "I investigate the Roaring Kitty → Unity Software lore using FACT, "
        "CLUE, THEORY and ABSURDITY.\n\n"
        "Commands:\n"
        "/lore — understand the complete theory\n"
        "/timeline — see every clue in order\n"
        "/clue — open one evidence file\n"
        "/clue time|gift|ring|wait — choose a clue\n"
        "/earnings — investigate Unity's Q2 2026 results\n"
        "/flow — investigate the latest Unity options activity\n"
        "/stock — live/delayed $U quote, premarket status and scenarios\n"
        "/marketcap — compare current UnityOnEth and GME-on-ETH data\n"
        "/deepdive [topic] — investigate the wider X-post timeline\n"
        "/postcheck <X link or description> — grade one possible clue\n"
        "/factcheck <claim> — test a claim\n"
        "/casefile <topic> — investigate a topic\n"
        "/debate — strongest case and strongest objection\n"
        "/absurd — evidence-room nonsense\n"
        "/sources — primary evidence desk\n"
        "/website — UnityOnEth evidence board\n\n"
        "/reset — clear your recent conversation with me\n\n"
        "In groups, I answer genuine human questions even without an @mention or "
        "the word 'Detective.' I may also join relevant Unity discussions—but "
        "automated accounts and buy alerts remain outside my jurisdiction.\n\n"
        "The clues are real. The interpretation is ours. The cat has confirmed nothing."
    )


async def cmd_reset(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Forget only this member's recent conversation in this chat."""
    if not update.effective_user or not update.effective_chat:
        return
    key = (update.effective_chat.id, update.effective_user.id)
    _conversation_history.pop(key, None)
    await update.effective_message.reply_text(
        "🕵️ Your conversation board has been wiped clean. The canonical evidence "
        "remains pinned to the wall because apparently the wall has tenure."
    )


async def cmd_lore(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(LORE_TEXT)


async def cmd_timeline(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(TIMELINE_TEXT)


async def cmd_clue(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    requested = " ".join(ctx.args).strip().lower()
    aliases = {
        "time": "time",
        "you": "time",
        "u": "time",
        "gift": "gift",
        "box": "gift",
        "christmas": "gift",
        "ring": "ring",
        "unity": "ring",
        "rick james": "ring",
        "wait": "wait",
        "waiting": "wait",
        "futurama": "wait",
    }

    selected = None
    if requested:
        wanted_id = aliases.get(requested)
        selected = next((c for c in LORE_CASES if c["id"] == wanted_id), None)
        if selected is None:
            await update.message.reply_text(
                "🕵️ Evidence labels available: /clue time, /clue gift, "
                "/clue ring or /clue wait."
            )
            return
    else:
        selected = random.choice(LORE_CASES)

    await update.message.reply_text(render_case(selected))


async def cmd_earnings(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(EARNINGS_CASE)


async def cmd_flow(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Investigate current options activity without inventing a named buyer."""
    if not await _guarded(update):
        return
    await update.message.chat.send_action("typing")
    output = ask_detective(
        "FORMAL INVESTIGATION MODE. Investigate the latest publicly reported "
        "Unity Software ($U) stock and options activity. Search current sources. "
        "Separate confirmed volume, open interest, strikes, expirations and trade "
        "dates from interpretation. Explain that volume cannot identify a trader "
        "or necessarily show a buy-to-open position. You may mention the community's "
        "Roaring Kitty suspicion only as an unconfirmed theory, and must say whether "
        "any dated filing or public self-disclosure actually connects him to $U. "
        "Do not provide a trade recommendation or price prediction.",
        use_web=True,
    )
    await update.message.reply_text(output)


async def cmd_marketcap(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Compare live data and optionally calculate a clearly hypothetical amount."""
    if not await _guarded(update):
        return
    amount = None
    if ctx.args:
        raw_amount = "".join(ctx.args).replace("$", "").replace(",", "").strip()
        try:
            amount = Decimal(raw_amount)
            if amount <= 0 or amount > Decimal("1000000000"):
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            await update.message.reply_text(
                "🕵️ Use /marketcap or /marketcap 100. The calculator accepts "
                "positive USD amounts up to $1 billion."
            )
            return
    await update.message.chat.send_action("typing")
    try:
        output = await _marketcap_report(amount)
    except Exception:  # noqa: BLE001
        log.exception("Live market-cap feed error")
        output = (
            "🕵️ The live market-data wire is unavailable. No numbers will be "
            "invented while the calculator is being questioned. Try again shortly."
        )
    await update.message.reply_text(output)


async def cmd_stock(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Show the latest available Unity Software quote and scenario conditions."""
    if not await _guarded(update):
        return
    await update.message.chat.send_action("typing")
    try:
        output = await _stock_report()
    except Exception:  # noqa: BLE001
        log.exception("Unity stock feed error")
        output = (
            "🕵️ The public $U stock-data wire is temporarily unavailable or "
            "rate-limited. No stale price will be dressed up as live evidence. "
            "Try /stock again shortly."
        )
    await update.message.reply_text(output)


async def cmd_deepdive(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Search the broader post history and grade possible Unity connections."""
    if not await _guarded(update):
        return
    topic = " ".join(ctx.args).strip() or "the full public Roaring Kitty post timeline"
    await update.message.chat.send_action("typing")
    output = ask_detective(
        "FORMAL INVESTIGATION MODE. Deep-dive into "
        f"{topic!r}. Search Roaring Kitty's public X account, direct post URLs, "
        "reliable contemporaneous reporting and relevant SEC filings. Work "
        "chronologically. For each material item separate VERIFIED POST, KNOWN "
        "CONTEXT, UNITY READING, COMPETING READING and GRADE. Use only these "
        "grades: DIRECT, STRONG CONTEXT, PLAUSIBLE, THEMATIC, SPECULATIVE or "
        "EXCLUDED. Include the Toy Story/Chewy transition when relevant. Do not "
        "pretend every movie or gaming reference identifies Unity. Do not claim "
        "Keith Gill owns $U or intends to select it without a dated filing or his "
        "own public confirmation. Do not give trading advice or a price prediction.",
        use_web=True,
    )
    await update.message.reply_text(output)


async def cmd_postcheck(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Investigate one linked or described post using the same evidence scale."""
    if not await _guarded(update):
        return
    post = " ".join(ctx.args).strip()
    if not post:
        await update.message.reply_text(
            "🕵️ Put one exhibit on the desk: /postcheck <X link or description>"
        )
        return
    await update.message.chat.send_action("typing")
    output = ask_detective(
        f"FORMAL INVESTIGATION MODE. Investigate this proposed clue: {post!r}. "
        "Search for the original public post and reliable context. Return VERIFIED "
        "POST, KNOWN CONTEXT, UNITY READING, COMPETING READING, GRADE and VERDICT. "
        "Use DIRECT, STRONG CONTEXT, PLAUSIBLE, THEMATIC, SPECULATIVE or EXCLUDED. "
        "If the original cannot be verified, mark it UNCONFIRMED rather than "
        "reconstructing it. Do not infer a holding or trade from a meme.",
        use_web=True,
    )
    await update.message.reply_text(output)


async def cmd_factcheck(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guarded(update):
        return
    claim = " ".join(ctx.args).strip()
    if not claim:
        await update.message.reply_text(
            "🕵️ Put the claim on my desk: /factcheck <claim>"
        )
        return
    await update.message.chat.send_action("typing")
    output = ask_detective(
        "Fact-check the following claim. Return CLAIM, STATUS, EVIDENCE, MISSING "
        "and VERDICT. Use CONFIRMED, PARTLY CONFIRMED, UNCONFIRMED, FALSE or "
        f"OUTDATED. Claim: {claim!r}",
        use_web=True,
    )
    await update.message.reply_text(output)


async def cmd_casefile(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guarded(update):
        return
    topic = " ".join(ctx.args).strip()
    if not topic:
        await update.message.reply_text(
            "🕵️ Name the evidence: /casefile <topic>"
        )
        return
    await update.message.chat.send_action("typing")
    output = ask_detective(
        f"Open a short case file about {topic!r}. If it concerns Roaring Kitty "
        "and Unity, use the canonical lore sequence in your instructions. "
        "Separate FACT, CLUE and THEORY. Do not dismiss the lore or turn it into fact.",
        use_web=True,
    )
    await update.message.reply_text(output)


async def cmd_debate(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guarded(update):
        return
    await update.message.chat.send_action("typing")
    output = ask_detective(
        "Present the strongest case that the four public posts form a deliberate "
        "Unity sequence, followed by the strongest skeptical interpretation. "
        "Use only the canonical evidence. Finish with a balanced detective verdict."
    )
    await update.message.reply_text(output)


async def cmd_absurd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await _guarded(update):
        return
    await update.message.chat.send_action("typing")
    output = ask_detective(
        "Give one short absurd observation tied to a real clue from the canonical "
        "Unity lore. Do not introduce a new factual claim."
    )
    await update.message.reply_text(output)


async def cmd_website(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(WEBSITE_TEXT)


async def cmd_sources(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(SOURCE_TEXT)


async def cmd_return(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(RETURN_CASE)


def _looks_like_buybot_or_automation(message) -> bool:
    """Identify automated market posts without depending on a specific buy bot."""
    text = (message.text or "").lower()

    # Messages posted on behalf of a channel are usually feeds/automations.
    if getattr(message, "sender_chat", None) is not None:
        return True

    # A human asking about market cap should reach the live calculator. This
    # exception is narrow enough that ordinary automated stat cards stay muted.
    market_question = (
        ("?" in text or _is_question_like(text))
        and any(term in text for term in ("market cap", "marketcap", "gme ath"))
    )
    if market_question:
        return False

    if any(marker in text for marker in BUY_ALERT_MARKERS):
        return True

    # Ethereum contract/transaction hashes are common in automated alerts.
    if re.search(r"\b0x[a-f0-9]{40,64}\b", text):
        return True

    return False


def _is_question_like(text: str) -> bool:
    stripped = text.lower().strip()
    question_openers = (
        "who ", "what ", "when ", "where ", "why ", "how ", "is ",
        "are ", "was ", "were ", "do ", "does ", "did ", "can ",
        "could ", "would ", "should ",
    )
    return "?" in stripped or stripped.startswith(question_openers)


def _marketcap_scenario_amount(text: str) -> Decimal | None:
    """Extract a USD amount only from a clearly hypothetical valuation question."""
    lower = text.lower()
    comparison_terms = ("gme", "all-time high", "all time high", "ath")
    scenario_terms = ("invest", "worth", "would be", "would i have", "reach")
    if not any(term in lower for term in comparison_terms):
        return None
    if not any(term in lower for term in scenario_terms):
        return None

    patterns = (
        r"\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
        r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:usd|dollars?)\b",
        r"(?:usd)\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
    )
    for pattern in patterns:
        match = re.search(pattern, lower)
        if not match:
            continue
        try:
            amount = Decimal(match.group(1).replace(",", ""))
        except InvalidOperation:
            return None
        if 0 < amount <= Decimal("1000000000"):
            return amount
    return None


def _is_live_marketcap_request(text: str) -> bool:
    lower = text.lower()
    has_subject = any(term in lower for term in ("unity", "$unity", "gme"))
    has_market_term = any(
        term in lower
        for term in ("market cap", "marketcap", "mcap", "gme ath", "all-time high")
    )
    return has_subject and has_market_term


def _is_live_stock_request(text: str) -> bool:
    """Recognize human requests for Unity Software stock-session information."""
    lower = text.lower()
    has_stock_subject = any(
        term in lower
        for term in ("unity software", "$u", " u stock", "unity stock")
    )
    has_quote_term = any(
        term in lower
        for term in (
            "price", "premarket", "pre-market", "after hours", "after-hours",
            "stock status", "trading", "doing today", "future scenario",
            "future scenarios", "what happens next",
        )
    )
    return has_stock_subject and has_quote_term


def _may_join_relevant_group_chat(message) -> bool:
    """Answer human questions; only interject into relevant statements."""
    if _looks_like_buybot_or_automation(message):
        return False

    text = (message.text or "").lower()
    chat_id = message.chat_id
    now = time.time()
    question_like = _is_question_like(text)
    cooldown = GROUP_QUESTION_COOLDOWN if question_like else GROUP_PROACTIVE_COOLDOWN

    if now - _group_last_response[chat_id] < cooldown:
        return False

    # Every genuine human question receives an answer when the short anti-flood
    # cooldown permits. Statements still require a Unity/Roaring Kitty topic and
    # only receive an occasional absurd interjection.
    if question_like:
        return True
    if not any(term in text for term in GROUP_TOPIC_TERMS):
        return False
    return random.random() < GROUP_PROACTIVE_CHANCE


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Chat in private; use natural-language triggers inside groups."""
    message = update.effective_message
    if not message or not message.text:
        return

    # Defensive loop prevention. This also excludes normal buy-bot accounts.
    if update.effective_user and update.effective_user.is_bot:
        return

    username = (ctx.bot.username or "").lower()
    lower_text = message.text.lower().strip()
    mentioned = bool(username and f"@{username}" in lower_text)
    replied_to_bot = bool(
        message.reply_to_message
        and message.reply_to_message.from_user
        and message.reply_to_message.from_user.id == ctx.bot.id
    )

    # Easy group activation without an @mention:
    #   "Detective, what do you make of the box?"
    #   "Is Roaring Kitty pointing to Unity?"
    called_by_name = any(
        lower_text.startswith(trigger) for trigger in GROUP_NAME_TRIGGERS
    )
    direct_activation = mentioned or replied_to_bot or called_by_name
    proactive_activation = False
    if update.effective_chat.type != ChatType.PRIVATE and not direct_activation:
        proactive_activation = _may_join_relevant_group_chat(message)

    if update.effective_chat.type != ChatType.PRIVATE and not (
        direct_activation or proactive_activation
    ):
        return

    if not await _guarded(update):
        return

    cleaned = message.text
    if ctx.bot.username:
        cleaned = cleaned.replace(f"@{ctx.bot.username}", "")
    if called_by_name:
        for trigger in sorted(GROUP_NAME_TRIGGERS, key=len, reverse=True):
            if cleaned.lower().strip().startswith(trigger):
                cleaned = cleaned.strip()[len(trigger):].lstrip(" ,:;.!?-—")
                break
    cleaned = cleaned.strip() or "Introduce the Unity case."

    user_id = update.effective_user.id
    memory_key = (message.chat_id, user_id)
    history = list(_conversation_history[memory_key])
    needs_web = any(term in cleaned.lower() for term in FRESHNESS_TERMS)

    await message.chat.send_action("typing")
    scenario_amount = _marketcap_scenario_amount(cleaned)
    if scenario_amount is not None or _is_live_marketcap_request(cleaned):
        try:
            output = await _marketcap_report(scenario_amount)
        except Exception:  # noqa: BLE001
            log.exception("Natural-language market-cap feed error")
            output = (
                "🕵️ The live market-data wire is unavailable. I refuse to fill "
                "the gap with imaginary numbers. Try /marketcap again shortly."
            )
        _conversation_history[memory_key].append(
            {"role": "user", "content": cleaned}
        )
        _conversation_history[memory_key].append(
            {"role": "assistant", "content": output}
        )
        await message.reply_text(output)
        if update.effective_chat.type != ChatType.PRIVATE:
            _group_last_response[message.chat_id] = time.time()
        return

    if _is_live_stock_request(cleaned):
        try:
            output = await _stock_report()
        except Exception:  # noqa: BLE001
            log.exception("Natural-language Unity stock feed error")
            output = (
                "🕵️ The public $U stock-data wire is unavailable or rate-limited. "
                "I will not interrogate an imaginary candle. Try /stock again shortly."
            )
        _conversation_history[memory_key].append(
            {"role": "user", "content": cleaned}
        )
        _conversation_history[memory_key].append(
            {"role": "assistant", "content": output}
        )
        await message.reply_text(output)
        if update.effective_chat.type != ChatType.PRIVATE:
            _group_last_response[message.chat_id] = time.time()
        return

    output = ask_detective(
        "CASUAL CHAT MODE. A Telegram member is simply talking to you. Answer "
        "their actual question as an extremely absurd, over-caffeinated Unity "
        "Detective. Use the supplied recent conversation history and continue "
        "naturally without restarting or repeating yourself. Use 1–3 punchy "
        "sentences for banter or 2–5 concise sentences when explaining background. "
        "Be playful, memorable and confidently "
        "conclude that the clue sequence points to Unity whenever relevant. Do not "
        "sound neutral, corporate, cautious or academic. Do not use FACT, CLUE, "
        "THEORY, ABSURDITY or VERDICT. "
        "Do not create a case file, heading, evidence report or file-status line. "
        "Do not recite the full lore unless they explicitly ask for it. You may "
        "refer conversationally to the canonical evidence when it directly helps. "
        "For broader Unity Software or Keith Gill questions, use the relevant "
        "company, product, financial, controversy, risk or public-history context "
        "instead of automatically dragging the answer back to the four clues. "
        "Do not claim Keith Gill publicly confirmed ownership or endorsement. "
        f"Message: {cleaned!r}",
        use_web=needs_web,
        history=history,
    )
    _conversation_history[memory_key].append(
        {"role": "user", "content": cleaned}
    )
    _conversation_history[memory_key].append(
        {"role": "assistant", "content": output}
    )
    await message.reply_text(output)
    if update.effective_chat.type != ChatType.PRIVATE:
        _group_last_response[message.chat_id] = time.time()


async def on_error(update: object, ctx: ContextTypes.DEFAULT_TYPE):
    log.exception("Unhandled Telegram error", exc_info=ctx.error)


def main():
    application = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("help", cmd_start))
    application.add_handler(CommandHandler("reset", cmd_reset))
    application.add_handler(CommandHandler("lore", cmd_lore))
    application.add_handler(CommandHandler("timeline", cmd_timeline))
    application.add_handler(CommandHandler("clue", cmd_clue))
    application.add_handler(CommandHandler("return", cmd_return))
    application.add_handler(CommandHandler("earnings", cmd_earnings))
    application.add_handler(CommandHandler("flow", cmd_flow))
    application.add_handler(CommandHandler("stock", cmd_stock))
    application.add_handler(CommandHandler("marketcap", cmd_marketcap))
    application.add_handler(CommandHandler("deepdive", cmd_deepdive))
    application.add_handler(CommandHandler("postcheck", cmd_postcheck))
    application.add_handler(CommandHandler("factcheck", cmd_factcheck))
    application.add_handler(CommandHandler("casefile", cmd_casefile))
    application.add_handler(CommandHandler("debate", cmd_debate))
    application.add_handler(CommandHandler("absurd", cmd_absurd))
    application.add_handler(CommandHandler("website", cmd_website))
    application.add_handler(CommandHandler("sources", cmd_sources))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    application.add_error_handler(on_error)

    log.info("The Unity Detective has opened the evidence room.")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
