---
name: comet-kvm
description: "Work on another computer through its own screen, keyboard, mouse and power button, via a GL.iNet Comet KVM. Use when a machine with a Comet attached can't be reached or used over the network (hung, asleep, off, booting, stuck at a login or unlock screen), or when the work needs its display: firmware, installers, desktop apps."
---

# Operating through Comet

You are operating a physical computer. A successful input call confirms delivery
to the Comet. Check the screen or the computer itself to see what happened.

## Observe and act

- Discover configured Comets and name the intended endpoint on every operation.
- Observe before typing, clicking, or deciding which boot state you are in.
- Use short action sequences with a fresh screenshot at meaningful transitions.
- Give the screen time to update after input or a reboot.
- Prefer keyboard navigation for menus, dialogs, terminals, and firmware setup.
- Establish input focus before typing. Newlines can submit a form and tabs can move focus.
- Match the current layout and Caps Lock with harmless text first. Override
  `keymap` for a single `type_text` call if boot and desktop layouts differ.
  Chords use physical key positions.
- Keep credentials out of chat. For a masked field, enter without a newline
  and verify focus before pressing Enter. Some prompts give no visual feedback.
- For a shell handoff, take a screenshot with `for_cli: true`. Pass its
  `--session` to the CLI with the same Comet name. Recheck the target if refused.
- If another agent holds the keyboard, observe while you coordinate a handoff.

## Mouse

- Absolute coordinates cover the captured display, independent of image size.
- Prefer absolute positioning for desktops. Use short relative movements when
  firmware ignores absolute input. Observe the pointer before clicking.
- Relative motion is affected by remote acceleration and does not map to pixels.
- Movement calls switch modes. Wait for the pointer to respond.
- Remote natural-scrolling settings can reverse the visible effect of a wheel.

## Boot and power

- During POST, look for the setup or boot-menu key on screen. Use short
  presses and watch for the menu. Avoid navigating an unseen BIOS.
- A blank HDMI image can mean a boot transition, sleep, the wrong video output,
  or no signal. It does not establish power state or a crashed OS.
- Read ATX state before a button action. Short power presses follow the target's
  own behavior. Long presses and reset can interrupt writes and lose data.
- Prefer an orderly OS shutdown when it is responsive. After a power action,
  check power state and the screen to see whether boot completed.
- ATX reports may disagree. Compare the power field, LEDs, and video.

## Recovery

- Check a harmless, reversible input before declaring HID broken. Some Comets
  report keyboard offline even while input works.
- After a disconnect, check for held keys or mouse buttons. The server attempts
  release, but it cannot confirm input state after a connection loss.
- Cancelling typing can leave up to eight characters or an Enter in flight.
  Wait for the screen to settle before sending anything else.
- Never repeat a command or power press just because its response was lost.
- If video stays blank or input fails only in BIOS, see
  [troubleshooting.md](troubleshooting.md) for verified causes and source links.
