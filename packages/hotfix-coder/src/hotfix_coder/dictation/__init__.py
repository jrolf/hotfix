"""Hold-to-talk dictation for Hotfix Coder.

This package captures speech, prepares the audio, and sends it to a speech-to-text
provider. It must not import Textual, Rich, or ``hotfix_coder.neo_v7``, so the
later Hotfix server and Telegram path can reuse the same files.

The Neo V7 interface lives in ``hotfix_coder.neo_v7.dictation_view`` and
``hotfix_coder.neo_v7.dictation_ui``. Those modules call into this package.
"""
