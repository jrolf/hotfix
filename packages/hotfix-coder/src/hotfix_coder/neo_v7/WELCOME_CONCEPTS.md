# Neo V7 Welcome Screen Concepts

The welcome screen is selected via the `welcome_style` setting (currently `"forge"`). This document preserves all three candidate designs so we can swap or A/B test them later without redesigning from scratch.

## 1. Forge (Active Default)

A bold, animated ember-gradient block wordmark (`HOTFIX` + `CODER`), a crisp one-line tagline, the seven interaction modes rendered as a colored pipe row (clickable to switch mode), three action buttons (`New chat`, `Resume a session`, `Connect a model`), and a dim status footer.

```text
          ██  ██  ██████  ██████  ██████  ██████  ██  ██
          ██████  ██  ██    ██    █████     ██      ██
          ██  ██  ██████    ██    ██      ██████  ██  ██
                    C  O  D  E  R
                  Move fast and fix things

    Coder ━ Thinker ━ Planner ━ Inventor ━ Explorer ━ Executor ━ Breaker

        [ New chat ]   [ Resume a session ]   [ Connect a model ]

            ~/project  ·  deepseek-v4.1-flash  ·  Coder
```

## 2. Pipeworks

The wordmark sits inside an animated pipe diagram showing the Strategist feeding Scout, Researcher, Architect, Builder/Executor, and Verifier in their fixed role colors, communicating the multi-agent architecture immediately on launch.

```text
    ┏━━ Strategist ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
    ┃   HOTFIX CODER   Move fast and fix things                    ┃
    ┣━━ Scout ━━ Researcher ━━ Architect ━━ Executor ━━ Verifier ━┫
    ┃   [ New chat ]   [ Resume a session ]   [ Connect a model ]  ┃
    ┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛
```

## 3. Marquee

Ultra-spare wordmark and tagline only, with the three buttons underneath and no mode row or status line, for users who want maximum negative space.

```text
          ██  ██  ██████  ██████  ██████  ██████  ██  ██
                    C  O  D  E  R
                  Move fast and fix things

        [ New chat ]   [ Resume a session ]   [ Connect a model ]
```
