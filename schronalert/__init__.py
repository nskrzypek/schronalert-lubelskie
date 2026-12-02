"""SchronAlert – civil protection (Ochrona Ludności) assistant for Lubelskie.

AI-for-Good agent built with Google ADK. It helps residents of the Lubelskie
voivodeship to:
  1. find the nearest protective structure (schron / ukrycie / MDS),
  2. understand Polish siren signals (alarm vs. all-clear),
  3. calculate a 72-hour go-bag (plecak ewakuacyjny),
  4. recognise life-threatening situations and call 112 immediately.

All shelter data shipped with this repository is SYNTHETIC.
"""

from . import agent  # noqa: F401  (exposes `root_agent` / `app` for `adk web`)

__version__ = "1.0.0"
