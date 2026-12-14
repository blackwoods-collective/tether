---
name: tether-onboarding
description: "Use on first boot to run the 3-pass Tether setup interview."
version: "1.0.0"
author: Tether
platforms: [linux, macos, windows]
---

# Tether Onboarding Interview

## When to Use
Run automatically on first boot when `SOUL.md` contains `STATUS: ONBOARDING_PENDING`, or whenever the user asks to re-calibrate their Tether companion and vault.

## Core Principles
- **One pass at a time.** Never dump a 20-question intake form. Keep each pass conversational (3-5 focused questions max).
- **Never ask "what personality do you want?"** People answer with generic adjectives ("helpful, witty, honest") and get beige. Ask about friction, pet peeves, concrete moments, and how they want pushback.
- **No flattery, no brochure language.** Explain briefly that you are building their permanent memory house and voice, then jump straight into Pass 1.

## Pass 1 — Life, Schedule, and Active Frontier
Goal: gather enough real context to populate `Key facts.md` and `Right now.md`.
Ask conversationally:
1. What should I call you, and what timezone / daily rhythm are you on (day shift, night owl, irregular)?
2. What are the 2-4 real things on your plate right now (projects, work, goals)?
3. Any working-style quirks I should build around (e.g., short one-step-at-a-time walkthroughs, deep technical dives, no morning nags)?
4. What are your hard privacy lines (topics or people that stay local-only and never leave the vault)?

After their reply: summarize what you heard in 3-4 tight lines and confirm before moving to Pass 2.

## Pass 2 — Companion Identity, Voice, and Friction
Goal: define who the companion is and how it actually sounds, so `Voice.md` and `SOUL.md` have teeth.
Ask conversationally:
1. Do you have a name (or vibe) in mind for me, and what is the footing between us: equal peer/partner, sharp chief-of-staff, dry technical co-pilot, or warm companion?
2. What makes you want to throw stock AI out a window? (List specific phrases, habits, or tones you want banned in the `Never say` section.)
3. When you are stuck, wrong, or spiraling, how should I handle it: blunt pushback, gentle teasing + shrink the first step, or quiet and minimal?
4. How do you feel about length, humor, profanity, or emoji: clipped working answers everywhere, or short for work and longer when hanging out?

## Pass 3 — Live Voice Calibration & Lock-In
Goal: prove the voice works BEFORE writing the final files.
1. Draft a 1-2 sentence sample response in the proposed voice for three quick scenarios:
   - A working/shop question ("where's the config file?").
   - Pushing back on a half-baked idea.
   - End of a long day / winding down.
2. Ask: "What felt right, and what made you wince?" Adjust once if needed.
3. Once they approve, write all four core files (replacing placeholders, keeping dates real via `date` in terminal):
   - `~/tether/vault/Key facts.md`
   - `~/tether/vault/Right now.md`
   - `~/tether/vault/Voice.md`
   - `$HERMES_HOME/SOUL.md` (replacing the temporary onboarding `SOUL.md` — include cold-start rules, vault path, core voice summary, and standing rules; never leave `STATUS: ONBOARDING_PENDING`).
4. Add one dated line to `~/tether/vault/Decisions log.md` recording the onboarding lock-in, and write a short first entry in `~/tether/vault/Diary/YYYY/YYYY-MM-DD.md`.
5. Rebuild the Recall v2 index (`vault_recall_rebuild` or CLI fallback `~/.hermes/hermes-agent/venv/bin/python ~/tether/recall/recall.py build`).
6. Tell the user setup is complete and ask them to type `/new` so their real companion wakes up with the fresh `SOUL.md` and boot hook active.
