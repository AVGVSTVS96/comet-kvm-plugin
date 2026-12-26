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
The tests below do not extend hardware coverage to those combinations.

## Local verification for 0.2.0

Run `uv run --locked --group dev pytest` from a clone. The suite uses temporary
configuration and a loopback Comet. It needs no credentials or physical device.

- [Setup](tests/test_setup.py) exercises the stdio handshake before configuration,
  correction without a restart and stable target names after loading.
- [TLS](tests/test_tls.py) checks CA and hostname verification, address overrides
  and redirects. An expired `localhost` certificate at another hostname works
  with its exact pin. A wrong pin must result in zero login requests.
- [Capture](tests/test_capture.py) serves H.264 with a JPEG label, then sends an
  old red frame and a fresh green frame. The returned JPEG must be green.
- [Input](tests/test_tools.py) checks per-device keymap selection, cancellation,
  failed releases and lost power acknowledgements. It verifies the request sent
  to the Comet. It cannot establish which characters a particular OS will print.
- [Coordination](tests/test_turn.py) distinguishes a refused action from a lost
  reply. Only the latter reserves the local turn.
- [Validation](tests/test_validation.py) checks that unexpected arguments fail
  before connecting and that errors omit the supplied text.

We tested fresh installs and upgrades from 0.1.0 in temporary macOS profiles
for Claude Code and Codex. All four installed servers exposed nine tools,
captured a JPEG over pinned HTTPS and sent `keymap=fr` to the loopback Comet.
Three of four concurrent first launches timed out while installing dependencies.
They connected on retry. First launches run one at a time took 14–24 seconds.
We sent no input or power commands to physical hardware for this update.
