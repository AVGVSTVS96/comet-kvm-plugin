# What has been tested

## Physical Comet

On September 17, 2026, the original integration ran against one **GL.iNet
Comet Pro RM10, firmware 1.7.2 release1**, from macOS. The test used MCP over
stdio, verified HTTPS and a Comet password from Keychain.

| Operation | Observed result |
| --- | --- |
| Start and log in | A short ATX press powered on the computer. Screenshots showed the disk-unlock prompt and, after a saved credential was typed, the desktop. |
| Capture | The snapshot endpoint returned H.264 labeled as JPEG, and preview returned HTTP 500. Direct video yielded usable images at 1600 and 2560 pixels wide. One capture timed out during reboot. A later observation succeeded. |
| Keyboard | A test character appeared in the unlock field and Backspace removed it. A chord opened a terminal where a mixed-case command with punctuation ran. |
| Mouse | Absolute placement, relative motion, switching back to absolute, double-click selection and scrolling all had visible effects. |
| Power | Reset led back to the unlock prompt. A long power press returned the computer to its original off state. The power field and LED reading sometimes disagreed. |
| Session | Login, reuse, reconnect and logout worked. |

This established pre-OS disk unlock. **BIOS setup entry was never confirmed.**
Results may differ with another model, firmware, keyboard layout or video mode.

On December 26, 2026, we checked **0.3.0** on an RM10 without sending input
or pressing a power button. We authenticated with a private CA, read ATX
status, then pinned the verified leaf certificate and captured a 640 × 268
JPEG through direct video. The Comet listed `fr`, `bepo`, `en-us` and
`en-us-altgr-intl`. Physical typing on those layouts remains unverified.

## Local verification for 0.3.0

Run `uv run --locked --group dev pytest` from a clone. The suite uses temporary
configuration and a loopback Comet. It needs no credentials or physical device.

- [Setup](tests/test_setup.py) exercises the stdio handshake before configuration,
  correction without a restart and stable target names after loading.
- [TLS](tests/test_tls.py) checks CA and hostname verification, address overrides
  and redirects. An expired `localhost` certificate at another hostname works
  with its exact pin. A wrong pin must result in zero login requests.
- [Capture](tests/test_capture.py) serves H.264 with a JPEG label, delays a
  burst of old frames and checks both changing and static screens. A single
  cached frame followed by silence must fail.
- [Input](tests/test_tools.py) covers one-call layout overrides, failed
  releases and lost power acknowledgements. [Cancellation](tests/test_typing.py)
  keeps the simulated keyboard typing after disconnect. Later batches and
  Enter must stay unsent, and a cancelled chord must release its modifiers.
- [Channels](tests/test_channels.py) checks that a screenshot waits for a
  held key before starting video. [Turns](tests/test_turn.py) covers refused
  actions, abandoned writes and recovery after the quiet period.
- [Shell handoff](tests/test_session.py) passes an observation from stdio MCP
  to a separate CLI process. If the name points elsewhere, the replacement
  Comet must receive zero login requests.
- [Validation](tests/test_validation.py) checks that unexpected arguments fail
  before connecting and that errors omit the supplied text.

We tested fresh installs and upgrades from 0.2.0 in temporary macOS profiles
for Claude Code and Codex. All four installed servers exposed nine tools,
captured a JPEG over pinned HTTPS, sent `keymap=fr` for one call and resumed
with `en-us`. We also checked the handoff to the CLI and back. These tests
used a loopback Comet.
