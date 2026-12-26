# comet-kvm

**When SSH stops answering, ask Claude Code or Codex what’s on the screen.**

Connect a [GL.iNet Comet](https://docs.gl-inet.com/kvm/en/) to a computer’s HDMI
and USB ports. Install this plugin on the agent’s machine. It can see the screen
and use the keyboard and mouse even before the other computer boots.

> My server hasn’t come back after a reboot. Take a screenshot through the Comet
> named `server` and tell me where it’s stuck. Don’t send any input.

With an ATX accessory, the agent can also operate the power and reset buttons.
On a **Comet Pro RM10 running 1.7.2 release1**, we
[powered on a machine, unlocked its disk and reached the desktop](verification.md).

## Install

The agent host needs macOS or Linux, a network route to the Comet and
[uv](https://docs.astral.sh/uv/getting-started/installation/). First launch
installs Python 3.11+ and the locked dependencies. If your client times out
during that download, reconnect the plugin and try `list_comets` again.

**Claude Code**

```sh
claude plugin marketplace add AVGVSTVS96/comet-kvm-plugin
claude plugin install comet-kvm@comet-kvm
```

**Codex**

```sh
codex plugin marketplace add AVGVSTVS96/comet-kvm-plugin
codex plugin add comet-kvm@comet-kvm
```

**Already installed?** Run `codex plugin marketplace upgrade comet-kvm` in
Codex. For Claude Code, run `claude plugin marketplace update comet-kvm` then
`claude plugin update comet-kvm@comet-kvm`. Restart the client. Shell users
upgrading from 0.2.0 need [one new flag](#shell-and-other-mcp-clients).

## Get a picture

Use a trusted LAN for setup. If in doubt, put just your computer and the
Comet on a private router. [Find the Comet’s IP in the router](https://docs.gl-inet.com/kvm/en/user_guide/gl-rm1/quick_setup_guide/#local-access),
open that address over HTTPS and set the **Comet admin password** on first use.

### HTTPS

**Factory certificate?** The plugin won’t inherit your browser’s exception.
Before the first screenshot, get the fingerprint of the
[certificate on the Comet](https://github.com/gl-inet/glkvm/blob/3e8dd23c4bd638a4650433664cc3b0f3b4d29395/kvmd/apps/kvmd/api/system.py#L79-L83).
Run this in [Toolbox → Terminal → Access](https://docs.gl-inet.com/kvm/en/user_guide/gl-rm1/console_guide/#terminal)
or a verified SSH session to the Comet.

```sh
openssl x509 -in /etc/kvmd/user/ssl/server.crt -noout -fingerprint -sha256
```

Copy the 32 hex bytes after `=` into `cert_sha256` below. Colons are optional.
Only pin a certificate unique to this Comet. The exact match replaces chain,
hostname and date checks. Verify any replacement on the Comet before changing
the pin.

If you [installed a trusted certificate](https://docs.gl-inet.com/kvm/en/faq/privacy_error_from_your_browser/#can-i-use-my-own-certificate),
[omit the pin](config.example.json) and use the certificate’s hostname in
`url`. For a private CA, set `ca_file` to its PEM file. Plain HTTP exposes
the session, credentials and input.

### Configuration

On macOS, save the Comet password in Keychain. Enter it when prompted.

```sh
security add-generic-password -s comet-kvm -a admin -w
```

Create `~/.config/comet-kvm/config.json` on the agent host. Paste the
fingerprint and use the Comet’s IP if `glkvm.local` doesn’t resolve. On Linux,
replace the Keychain command with your password helper or use `password` below.

```json
{
  "comets": {
    "server": {
      "url": "https://glkvm.local",
      "cert_sha256": "paste the Comet fingerprint here",
      "password_command": ["security", "find-generic-password", "-s", "comet-kvm", "-a", "admin", "-w"]
    }
  }
}
```

Each Comet needs a URL and one password source.

| Field | What to set |
| --- | --- |
| `url` | The Comet’s [HTTPS origin](#https), including the port if needed. |
| `username` | Defaults to `admin`. |
| `password_command` | A program and arguments, run without a shell. It must print the password to stdout. |
| `password` | An alternative to the helper. Protect the file with `chmod 600 ~/.config/comet-kvm/config.json`. |
| `address` | A different host or IP to connect to. Keep the certificate’s DNS name in `url`. |
| `ca_file` | Path to a private CA’s PEM file. Requires HTTPS. |
| `cert_sha256` | [Pin one HTTPS certificate](#https). Omit `ca_file` when pinning. |
| `keymap` | [Keyboard layout](#keyboard-layout) for typing. Defaults to `en-us`. |

### Check the connection

1. Ask for `list_comets`. It should return `server` without connecting. Fix any
   configuration errors and try again.
2. Ask for a `screenshot` of `server`. This checks login and HDMI capture.
   Anything on screen can enter the chat.
3. Confirm the machine and focus before typing. A reset can lose unsaved work.

After `list_comets` succeeds, restart the MCP server to pick up any edits,
including a new pin. Until then, names stay bound to the original devices.

### Keyboard layout

`type_text` sends printable ASCII, tabs and newlines. For French AZERTY, set
`"keymap": "fr"` on the Comet in your config. This changes the keystrokes used
to type `az12`. Accented text such as `é` is still rejected before typing.

If disk unlock and the desktop use different layouts, pass `keymap` to
`type_text` for just that call. Pick a [layout installed on the Comet](https://github.com/gl-inet/glkvm/tree/cb29f689b9bd9830133943ec3c88564ea15b6fd7/contrib/keymaps)
and test a harmless character first. `press_keys` sends physical key codes.

## Controls

Every hardware call names its Comet. See the [operating skill](skills/comet-kvm/SKILL.md).

| Task | Tools |
| --- | --- |
| Find a device and observe it | `list_comets`, `screenshot` (JPEG, optional maximum width) |
| Type or send a chord | `type_text`, `press_keys` |
| Move and click | `move_mouse` (absolute or relative), `click_mouse` at the current pointer, `scroll` |
| Check or press a wired ATX button | `power_state`, `press_atx` (power, long power, reset) |

### How it works

**Observe.** A screenshot tries the JPEG endpoint first. Some Comets return
H.264 instead. For direct H.264 or H.265 video, the plugin requests a new
keyframe and skips frames received before the server answers a ping. The
protocol gives no exact image age. Allow time for changes to appear.

**Check interrupted input.** Text travels in batches of up to eight characters.
Enter travels separately. Cancelling stops later batches, but a submitted batch
can still arrive. The plugin attempts to release held keys and buttons and
never replays uncertain actions.

**Take turns.** Calls to one Comet run one at a time. After attempted input
or power, other local agents can observe but must wait 60 seconds to act.
Agents sharing one MCP server share a turn. Separate processes can identify
the same agent via `COMET_KVM_AGENT`, a Claude session ID or a Codex thread ID.
If a process dies mid-action, even its own agent may have to wait.

The guard only coordinates processes using the same host and port in `url`
and the same state directory (`$XDG_STATE_HOME/comet-kvm`, default
`~/.local/state/comet-kvm`). Some clients omit `XDG_STATE_HOME` when launching
MCP. Match that environment in the shell. Coordinate separately with anyone
using a browser or another host.

## Shell and other MCP clients

The plugins don’t install a global shell command. You can run the same tools
from a clone with uv.

```sh
git clone https://github.com/AVGVSTVS96/comet-kvm-plugin
cd comet-kvm-plugin
uv run --locked comet-kvm call list_comets
uv run --locked comet-kvm call screenshot '{"comet":"server"}' --out screen.jpg
```

**Upgrading from 0.2.0?** CLI input and power commands now require `--session`.
A successful `screenshot` or `power_state` prints this flag and its value to
stderr. To continue from MCP, ask for a screenshot with `for_cli: true`.
Ordinary MCP calls need no flag.

Inspect `screen.jpg` and confirm focus. Replace `VALUE` with the printed value.
Reuse it for subsequent calls, including screenshots, to keep your turn.

```sh
uv run --locked comet-kvm call type_text '{"comet":"server","text":"hello"}' --session VALUE
uv run --locked comet-kvm call screenshot '{"comet":"server"}' --session VALUE --out after.jpg
```

The CLI reloads the config on each call and refuses a session if the named
target or state directory changed. It cannot detect a swapped HDMI cable
or a change in focus. Take another look after any change.

For a masked login field, pipe a credential from your own helper to keep it
out of chat and command arguments. `--stdin` removes one trailing newline.
Any remaining newline presses Enter.

```sh
credential-helper | uv run --locked comet-kvm call type_text '{"comet":"server"}' --session VALUE --stdin text
```

Other MCP clients can launch the server over stdio with the following settings.

```json
{
  "command": "uv",
  "args": ["run", "--directory", "/absolute/path/to/comet-kvm-plugin", "--locked", "comet-kvm"]
}
```

Pass `--config PATH` before `call` or set `COMET_KVM_CONFIG` for a different
file. Environment settings only apply if the client forwards them to the server.

## Development

```sh
uv run --locked --group dev pytest
uv run --locked --group dev ruff check
uv run --locked --group dev ruff format --check
```

The tests use a loopback Comet. See [verification](verification.md) for hardware
coverage and [AGENTS.md](AGENTS.md) for design decisions.

Protocol references include
[MooseGooseConsulting’s integration](https://github.com/MooseGooseConsulting/comet-kvm-codex-plugin/tree/ac8e4dd99c74c678bb99e2330d7f4ab2e37541d9),
[GL.iNet’s firmware](https://github.com/gl-inet/glkvm/tree/3e8dd23c4bd638a4650433664cc3b0f3b4d29395)
and the [PiKVM API](https://docs.pikvm.org/api/). Thanks to
[@amzd12](https://github.com/AVGVSTVS96/comet-kvm-plugin/pull/2) for certificate
pinning and configurable keyboard layouts.

[MIT](LICENSE)
