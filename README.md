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

## Get a picture

Create `~/.config/comet-kvm/config.json` on the agent host. This
[example](config.example.json) reads the **Comet password** from an existing
macOS Keychain item with service `comet-kvm` and account `admin`.

```json
{
  "comets": {
    "server": {
      "url": "https://glkvm.local",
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
| `ca_file` | Path to a private CA’s PEM file. |
| `cert_sha256` | [Pin one certificate](#https) instead of using a CA. |
| `keymap` | [Keyboard layout](#keyboard-layout) for typing. Defaults to `en-us`. |

**Check the connection**

1. Ask for `list_comets`. It should return `server` without connecting. Fix any
   configuration errors and try again.
2. Ask for a `screenshot` of `server`. This checks login and HDMI capture.
   Anything on screen can enter the chat.
3. Confirm the machine and focus before typing. A reset can lose unsaved work.

Once loaded, names stay bound to their devices until you restart the MCP server.

### HTTPS

Default verification checks the certificate chain and hostname. If your Comet
has a self-signed certificate, you can pin its **exact certificate** with
`cert_sha256`. First verify independently that the certificate belongs to this
Comet and is unique to it.

```sh
openssl x509 -in trusted-comet.pem -noout -fingerprint -sha256
```

Use the 32 hex bytes after `=`, with or without colons. Pinning replaces chain,
hostname and date checks. Verify any replacement certificate before changing the pin.
`ca_file` and `cert_sha256` are mutually exclusive and require HTTPS.
Plain HTTP exposes the session, credentials and input on the network.

### Keyboard layout

`type_text` sends printable ASCII, tabs and newlines through the Comet’s keymap.
For French AZERTY, add `"keymap": "fr"` to the endpoint.
Use a [layout installed on the Comet](https://github.com/gl-inet/glkvm/tree/cb29f689b9bd9830133943ec3c88564ea15b6fd7/contrib/keymaps)
that matches the active screen. Disk unlock and the desktop can use different
layouts. Test a harmless character first. `press_keys` sends physical key codes.

## Controls

Every hardware call names its Comet. See the [operating skill](skills/comet-kvm/SKILL.md).

| Task | Tools |
| --- | --- |
| Find a device and observe it | `list_comets`, `screenshot` (JPEG, optional maximum width) |
| Type or send a chord | `type_text`, `press_keys` |
| Move and click | `move_mouse` (absolute or relative), `click_mouse` at the current pointer, `scroll` |
| Check or press a wired ATX button | `power_state`, `press_atx` (power, long power, reset) |

### How it works

The server opens a session on first use and handles one call at a time per
Comet. Different Comets can work in parallel. If the snapshot endpoint serves
H.264 labeled as JPEG, PyAV decodes a fresh frame from the direct video stream.

**Check the result on screen.** The plugin never replays uncertain actions.
It attempts to release keys and buttons even on cancellation. After a disconnect,
check for stuck input.

**Take turns.** For 60 seconds after a hardware action is attempted, other
local agents can observe but can’t act. The guard requires a shared state
directory and the same host and port in `url`. It cannot see a browser
operator or another host. Set `COMET_KVM_AGENT` per agent. Otherwise the plugin
uses the Claude Code session ID or the OS process session.

## Shell and other MCP clients

The plugins don’t install a global shell command. You can run the same tools
from a clone with uv.

```sh
git clone https://github.com/AVGVSTVS96/comet-kvm-plugin
cd comet-kvm-plugin
uv run --locked comet-kvm call list_comets
uv run --locked comet-kvm call screenshot '{"comet":"server"}' --out screen.jpg
```

For a remote login, verify the screen and focus first. Pipe a credential from
your own helper to keep it out of chat and command arguments. `--stdin` removes
one trailing newline. Any remaining newline presses Enter.

```sh
credential-helper | uv run --locked comet-kvm call type_text '{"comet":"server"}' --stdin text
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
