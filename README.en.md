# Local AI stack

[Español](README.md)

Gufo (engine, GPU) → LiteLLM (API and keys) → Open WebUI (chat). Local network
and Cloudflare for sharing.

Runs on Podman (per-user Quadlet services) on an AMD Strix Halo PC.
`gufo-stack.exe` (a single file built with
[Cosmopolitan](https://github.com/jart/cosmopolitan)) generates the configuration
and drives everything.

> **`strix-serve.exe` is the one being maintained.** Same stack, with two
> inference engines (Gufo and Halogen), optional pieces and a `doctor`; same
> state and same units, so it can replace `gufo-stack`. See
> [strix-serve](#strix-serve).

## Addresses

| What | Where |
|---|---|
| Chat | http://127.0.0.1:3000 |
| LiteLLM dashboard | http://127.0.0.1:4000/ui |
| Keyed API (LiteLLM, models `gufo/<id>`) | http://127.0.0.1:4000/v1 |
| Main model, no key (Gufo) | http://127.0.0.1:8080/v1 |
| Extra models, no key | ports 8081, 8082… |

`127.0.0.1` is this PC's address. By default the same ports also listen on the
local network (see [Sharing on the local network](#sharing-on-the-local-network)).

## How ports are assigned

The stack assigns them; you never pass them:

| Port | Used by |
|---|---|
| 3000 | chat (fixed) |
| 4000 | LiteLLM (fixed) |
| 8080 | main model: the **first** one you pick in `up`, or the one set with `use` |
| 8081, 8082… | the other models, in the **order** you pick them in `up` or add them with `add` |

Example: `gufo-stack up qwen27-q4 qwen4-35b-a3b-q4` puts Qwen3.8 on 8080 and Qwen4 on 8081.
When you remove an instance, the rest move down a port. Port occupancy by other
programs is not checked. `gufo-stack ps` shows the current assignment.

Through LiteLLM (4000) the port does not matter: you request the model by name, `gufo/<id>`.

## Alias and completion (zsh)

In `~/.zshrc`:

    alias gufo-stack="$HOME/gufo/stack/gufo-stack.exe"
    alias strix-serve="$HOME/gufo/stack/strix-serve.exe"
    source "$HOME/gufo/stack/completion.zsh"

Open a new zsh terminal (or run `source ~/.zshrc` while in zsh). Then
`gufo-stack <Tab>` suggests commands, and `gufo-stack use <Tab>`, `add`, `remove`, `logs`…
suggest models. `strix-serve <Tab>` suggests its own (plus `doctor`, `component`
and `profile`, and the `up` options). In the examples below, `gufo-stack` is the
compiled binary.

## Getting started

    cd ~/gufo/stack
    gufo-stack up          # lists installed models; pick which ones to start
    gufo-stack up all      # all of them, no questions
    gufo-stack up qwen4-35b-a3b-q4 qwen27-q4   # those; the first one is the main model
    gufo-stack status      # what is running
    gufo-stack down        # stop everything (data is kept)

In the menu, type the numbers separated by spaces (the first one is the main
model), `a` for all, or Enter to cancel. The ones you do not pick are stopped.
If no model is installed, it tells you how to download one. With `autostart`,
the last selection starts at login without asking.

The menu also asks whether to start the chat (Open WebUI); the answer is
remembered (file `chat`) and menu-less `up` runs and `autostart` respect it.
To change it without opening the menu: `gufo-stack chat on|off`.

The first account created in the chat becomes the admin.
The LiteLLM username and keys are shown with `gufo-stack keys`.

After rebooting the PC you must run `gufo-stack up`, unless you enable
`gufo-stack autostart on` (starts at login).

## Models

    gufo-stack models              # list (--registry includes extensions)
    gufo-stack install <id>        # download
    gufo-stack use <id>            # change the main model
    gufo-stack rm <id>             # delete from disk

In LiteLLM and in the chat, every started model is called `gufo/<id>`, for
example `gufo/qwen27-q4`; `up` registers them and confirms it. The chat connects
to LiteLLM by itself. The shortcut to the main model (port 8080) also accepts
`local`, which is what OpenCode uses. The stack serves **text models** only:
voice, image, embeddings and reranking appear in the list but do not work with
`use` or `add`.

Guidance for 96 GB of GPU memory:

| Model | Download | Note |
|---|---|---|
| `qwen4-35b-a3b-q4` | 37 GB | tested |
| `qwen27-q4` | 20 GB | tested |
| `qwen27-q8`, `qwen4-35b-a3b-q8`, `inkling-2-mini` | 34, 63, 19 GB | untested |
| `flash-next-q4`, `deepseek41`, `minimax-h3` | over 100 GB | do not fit entirely in the GPU |

### Custom models (not installed with `gufo-stack install`)

Any GGUF can be used even if Gufo does not register it: create a folder in
`~/gufo/models/<id>/`, copy the weight `.gguf` there (if it is split into
several parts, copy all of them; no dflash or mmproj) and use `gufo-stack use <id>`
or `gufo-stack add <id>` like any other. `gufo-stack models` lists them separately and
`gufo-stack rm <id>` deletes the folder.

Installed this way (from [Rumiii/Qwen4-35B-A3B-Fable-5-Coder-GGUF](https://huggingface.co/Rumiii/Qwen4-35B-A3B-Fable-5-Coder-GGUF), a Qwen4-35B-A3B finetune for code and tool-calling, text only):

Tried and **deleted** (they do not load in Gufo): `fable5-coder-q4` (Q4_K_M,
34 GiB — `token_embd` in Q4_K and `per_layer` in Q5_0, types the loader
rejects) and `fable5-coder-q6` (Q6_K, 48 GiB — the loader requires
F32/BF16/Q8_0 on the GDN SSM tensors and that quantization ships them as
Q6_K). Both are fine for llama.cpp/Ollama.

Of the repo's 17 quantizations, the **only one compatible with Gufo is Q8_0**
(60 GB): it keeps the SSM tensors in F32/Q8_0 and the rest in Q8_0 (accepted
for experts, mixers and dense). It needs the same 4D header patch
(`tools/gguf_fix_dims.py`) and about 62 GB of GPU, so it goes as the main
model with context ≤256k, not next to the current one. It shares the DFlash2
drafter of `qwen4-35b-a3b-q4` (symbolic link).

<details>
<summary>The 4D header patch</summary>

Gufo's loader (`qwen4exp_model`) requires `ndim==2` on `token_embd.weight`
and specific types per tensor (Unsloth style). Every GGUF in that repo ships
all 912 tensors in 4D (`cols, rows, 1, 1`). For `fable5-coder-q6` only the
header was patched (strip the trailing ones and shift the offsets; the data
is not touched) with `tools/gguf_fix_dims.py`; the original header is kept
in `*.gguf.hdr.bak` next to each part. The patch works (the loader passes
shape validation and reaches the type checks), but Q6_K dies afterwards on
the SSM tensors.

Usage (one file per invocation; for a split GGUF, once per part):

    # 1. Dry run: writes nothing; shows the trimmed tensors, the new ndims
    #    and the shift it would apply
    python3 tools/gguf_fix_dims.py ~/gufo/models/<id>/<file>.gguf

    # 2. Apply: rewrites only the header, in place, and keeps the original
    #    in <file>.gguf.hdr.bak (if it already exists, it is not overwritten)
    python3 tools/gguf_fix_dims.py --apply ~/gufo/models/<id>/<file>.gguf
    python3 tools/gguf_fix_dims.py --apply ~/gufo/models/<id>/<file>-00002-of-00002.gguf

- `--force` skips the warning about offsets outside the data section
  (truncated test file); a complete GGUF should not need it.
- To undo: restore only the first bytes, without truncating the file:
  `dd if=<file>.gguf.hdr.bak of=<file>.gguf conv=notrunc`
  (a plain `cp` of the `.hdr.bak` would destroy the model data).
- After patching, load the model with `gufo-stack use <id>` or `add <id>` to
  check that Gufo accepts it.

</details>

Sampling recommended by the model author: with thinking (`reasoning_effort`
`high`/`xhigh`), `temperature=1.0, top_p=0.95, top_k=20`; without thinking
(`off`), `temperature=0.7, top_p=0.80, top_k=20, presence_penalty=1.5`.

### Several models at once

    gufo-stack add <id> [context]   # another Gufo instance with that model
    gufo-stack remove <id>          # stop it
    gufo-stack ps                   # picked models, status, context and port

### Metrics (tok/s)

    gufo-stack metrics

Reads each running instance's `/metrics` and prints one row per model:

| Column | Meaning |
|---|---|
| GEN | generated tokens/s (instantaneous, latest segment) |
| MEDIA | generated tokens/s since startup |
| PROMPT | prompt-processing tokens/s |
| DRAFT | speculative drafter (DFlash2/lookup) acceptance % |
| KV | KV cache usage % |
| PET | requests in flight |

For per-request tok/s, OpenAI-compatible clients usually print them
(`usage.completion_tokens / seconds`); `metrics` is for watching the stack as a
whole or comparing models.

### Gufo commands

    gufo-stack gufo <command>   # any gufo command, with GPU

Runs `gufo` inside the container with GPU access and `~/gufo/models` mounted
at `/models`; works with interactive commands (`chat`, `prompt`) and with the
ones the stack does not expose: `diagnose`, `bench`, `eval`, `transcribe`,
`speak`, `decide`, `video`, `extension`, `model clean`…

    gufo-stack gufo diagnose
    gufo-stack gufo model clean          # lists junk in models/ (delete: --delete)
    gufo-stack gufo bench --model /models/qwen4-35b-a3b-q4/Qwen4-35B-A3B-Q4_K_M.gguf

See [How ports are assigned](#how-ports-are-assigned).

- Qwen4 35B + Qwen3.8 27B use about 69 of 96 GB right after loading, and grow
  with long conversations. A third one would have to be small.
- With several instances, each one's RAM cache is limited to 4 GB
  (`CACHE_RAM_BYTES` variable).

### Context

When using the `up` menu, it asks for the context of each picked model. Enter
keeps the previous one (256k the first time). It accepts `32k`, `128k`, `1m` or
a token count (maximum `1m`).

| Model | Maximum |
|---|---|
| `qwen4-35b-a3b-q4` | 1m (loaded; reserves about 23 GB for the context) |
| `qwen27-q4` | 256k (beyond that, Gufo does not load it) |
| others | untested |

With Qwen4 at 1m, a second model may not fit.

Without the menu:

    gufo-stack up qwen4-35b-a3b-q4:128k qwen27-q4:32k   # one per model
    gufo-stack up -c 64k all                            # the same for all
    gufo-stack add qwen27-q4 32k

The context is remembered per model (the `contexts` file). A conversation that
fills 256k or 1m has not been tested.

## OpenCode

Configured in `~/.config/opencode/opencode.jsonc` to use the main model
directly on port 8080 (previous copy: `opencode.jsonc.bak`). OpenCode has
`limit.context` at 262144. If you start the main model with less, lower that
value or long conversations will fail.

## Sharing on the local network

By default the stack's ports are published on the whole local network: other
machines can use the chat, LiteLLM and the models directly with the host's IP.
`gufo-stack ps` shows a LOCAL NETWORK column with those addresses.

    gufo-stack lan off    # listen on 127.0.0.1 only again
    gufo-stack lan on     # publish on the local network again

- The choice is remembered (the `lan` file) and the next `up` respects it;
  `lan on|off` also restarts what is running to apply it right away.
- With firewalld active you must open the ports so others can connect:

      sudo firewall-cmd --permanent --add-port=3000/tcp --add-port=4000/tcp --add-port=8080-8099/tcp
      sudo firewall-cmd --reload

- The API requires a key (see `keys`) and the chat asks for an account, but
  direct model access (8080, 8081…) has no authentication: on a network you do
  not control, use `lan off`.

## Sharing over Cloudflare

    gufo-stack share         # publish the chat; if it is off, publishes the API
    gufo-stack share api     # publish LiteLLM (API and /ui dashboard)
    gufo-stack unshare       # cut public access

- Each `share` creates a temporary `*.trycloudflare.com` address.
- There is **a single tunnel**: `share api` replaces the chat one, and vice versa.
- If the chat is off, plain `share` publishes the API (see `chat on|off`).
- Before publishing, create your admin account in the chat.
- Chat sign-up is closed: other accounts are created from the admin panel.
- On the API, do not share the master key: create one key per person or
  application in the dashboard (*Virtual Keys*).

Own domain: create a tunnel in Cloudflare, put its token in `TUNNEL_TOKEN=` in
`.env` and configure the destination `http://stack-webui:8080` (chat) or
`http://stack-litellm:4000` (API) there.

## Troubleshooting

    gufo-stack logs gufo              # also: litellm, webui, db, tunnel
    gufo-stack logs gufo-qwen27-q4    # an extra instance

- *Port 8080 busy:* do not run `podman run … gufo serve` by hand while the stack is up.
- *A model does not load:* `use` falls back to the previous one and `add` removes the new instance.
- *Gufo does not see the GPU:* `sudo setsebool -P container_use_devices true` lets
  containers use devices (affects **all** containers on the PC).

## Tested on

Tests done on December 16, 17 and 18, 2026.

| Component | Version or data |
|---|---|
| System | Fedora Linux 45 (Workstation), kernel 7.3.9-300.fc45.x86_64 |
| CPU / GPU | AMD Ryzen AI Max+ 395, Radeon 8060S (gfx1151) |
| Memory | 96 GB assigned to the GPU in BIOS; about 31 GB for the system |
| Podman | 6.2.1 (rootless, `crun`) |
| Gufo | 0.43.0 (container image, ROCm 10.1.0) |
| Other | zsh 5.9.2, OpenCode 2.5.1, linux-firmware 20261124 |
| SELinux | Enforcing, `container_use_devices` enabled |

### System settings that were changed

- User in the `video` and `render` groups (already was).
- Locked memory unlimited, in `/etc/systemd/system/user@.service.d/memlock.conf`
  and `/etc/security/limits.d/90-gufo.conf`. The stack started without needing a reboot.
- `container_use_devices` was enabled, although `gufo diagnose` already saw the
  GPU without it. The stack has not been tested with that setting disabled.

`gufo diagnose` rated the machine as compatible, with two warnings: low GTT
limit (not changed) and NPU not accessible (not used).

### Results

| Test | Result |
|---|---|
| Qwen3.8 27B without acceleration | 12.3 tokens/s |
| Qwen3.8 27B with DFlash2 | 34 to 42 tokens/s |
| Qwen4 35B with DFlash2 | about 92 tokens/s |
| Both at once, one request each | about 58 (Qwen4) and 24 (Qwen3.8) tokens/s |
| LiteLLM API without key | rejected (401) |
| Cloudflare, chat and API | reachable from the public address |
| Context 256k | both models loaded |
| Context 1m | Qwen4 loads; Qwen3.8 does not |

These are one-off tests with different questions, not a benchmark: they serve
as guidance.

**Not tested:** boot after PC restart, `autostart`, tunnel with own domain,
image sending, OpenCode tools and conversations that fill the context.

`strix-serve` was tested end to end with Gufo (`up`, `down`, `status`, `ps`,
`metrics`, `doctor`, `component`, `profiles`, and requests both direct and through
LiteLLM). Halogen only with `--dry-run` and `doctor`: the first start downloads
about 118 GiB.

## strix-serve

`strix-serve.exe` is the same stack, with **two inference engines** and optional
pieces. It shares state and units with `gufo-stack` (same folder and same
`~/.config/containers/systemd/stack*`), so you can use either one and whichever
was started by hand is the one the other finds.

| Engine | Image | Weights | Notes |
|---|---|---|---|
| `gufo` | `ghcr.io/gufo-org/toolboxes/gufo-runtime:latest` | `.gguf` in `~/gufo/models` | the usual one; supports several instances |
| `halogen` | `ghcr.io/peonist-ai/halogen-flash-server:0.23.9` | `.hgn` in `~/halogen-models` | Qwen3.8-Flash-Next and derivatives; **one process only** |

### Getting started

    alias strix-serve="$HOME/gufo/stack/strix-serve.exe"
    strix-serve doctor                    # machine checks
    strix-serve up                        # repeats last engine and model
    strix-serve up                        # with Gufo active, opens the model menu
    strix-serve up qwen4-35b-a3b-q4       # Gufo with that model
    strix-serve up --halogen              # Halogen; first run downloads ~118 GiB
    strix-serve status | ps | metrics
    strix-serve down

### The two engines

Only one can run at a time: they share the GPU and the unified memory. `up`
detects who holds it (including a `gufo-stack` you started by hand), stops it and
starts the engine you asked for. If another process has `/dev/kfd` open, it lists
it and asks; without a terminal you need `--force`.

- `up --halogen [repo_or_file]`: the model is a Hugging Face repo (downloaded
  into `~/halogen-models`) or a `.hgn` already there.
- `up --halogen --npu`: also serves small models on the NPU (`decider-0.8b`,
  embeddings, reranker, guard…) behind the same port. It requires the fabric
  clock held (the `halogen-fabric-clock` unit); `doctor --npu` checks it.
- `up <model>` goes back to Gufo. `use` and `add` only exist with Gufo.

**With Halogen you cannot run more than one process at a time.** The server takes
the GPU and the unified memory (Flash-Next weights hold about 68 GiB pinned in
RAM), so there is no extra instance and no second engine: `add` refuses and
`up --halogen` drops any Gufo instances there were. If you want several models at
once, use Gufo (`up qwen4-35b-a3b-q4 qwen27-q4`).

Halogen listens on 8731 inside the container and is published on the stack port
(8080), so LiteLLM and the chat do not notice the change. The name it appears
under in the API is the one the server itself reports
(`halogen-qwen3.8-flash-next`); `up` reads it from `/v1/models` and hands it to
LiteLLM. The first start is slow: it downloads the weights and then loads ~68 GiB.

### Optional components

Besides the engine, the stack is four pieces; any of them can be turned off:

    strix-serve component             # status of the four
    strix-serve component webui off   # no chat
    strix-serve component litellm off
    strix-serve component db off      # LiteLLM starts without stored keys
    strix-serve component tunnel off  # no Cloudflare

Turning `litellm` off also disables the chat (it has nowhere to point).

### Profiles

    strix-serve profiles add rapido gufo qwen4-35b-a3b-q4 32768
    strix-serve profiles add flash halogen peonist-ai/halogen-qwen3.8-flash-next 262144
    strix-serve profiles              # list
    strix-serve up --profile rapido

Each line of the `profiles` file: `name engine model ctx npu port`, with `-` for
what it does not carry.

### up options

| Option | What it does |
|---|---|
| `-c, --ctx 128k` | context (accepts `32k`, `1m`, `262144`) |
| `--port 8081` | port of the main engine API |
| `--halogen` / `--gufo` | pick the engine |
| `--npu` | small models on the NPU (Halogen only) |
| `--halo-model <m>` | HF repo or `.hgn` for Halogen |
| `--chat` / `--no-chat` | force the chat without opening the menu |
| `--dry-run` | prints the generated Quadlet unit and starts nothing |
| `--force`, `--yes` | does not ask: frees the GPU even if it has to kill processes |

### doctor

`strix-serve doctor` checks without starting anything: `/dev/kfd` and permissions,
`render`/`video` groups, render nodes, GTT and VRAM carve-out, TTM limit,
available RAM and whether the model fits, NPU (`accel0`, `amdxdna`, IOMMU,
fabric clock), podman, port, SELinux (`container_use_devices`), `memlock`, and
the LiteLLM link. It exits 1 if there is any `[error]`.

### State and differences from gufo-stack

- Same state in the same folder (`model`, `extra`, `contexts`, `chat`, `lan`)
  plus `engine`, `npu`, `port`, `served`, `halo-model`, `components` and
  `profiles`.
- `up` without arguments repeats the last engine; with Gufo active it opens the
  menu, as before.
- Inherited fixes: `installed()` no longer lists `.` and `..` as models, and
  units are stopped one by one (with several in the same `systemctl`, a missing
  unit aborts the whole queue).
- The Python prototype lives in `strix-serve/`: a behavioural reference, not
  maintained.

## Files

| Path | Contents |
|---|---|
| `strix-serve.exe` | the stack with two engines (Gufo and Halogen), same Cosmopolitan format. The one being maintained: [strix-serve](#strix-serve) |
| `strix-serve.c` | source of `strix-serve.exe`. Rebuild: `cosmocc -O2 -o strix-serve.exe strix-serve.c` |
| `gufo-stack.exe` | the original stack, a single file: runs on Linux, Windows and macOS without dependencies. The zsh alias `gufo-stack` points here |
| `gufo-stack.c` | source of `gufo-stack.exe`. Rebuild: `cosmocc -O2 -o gufo-stack.exe gufo-stack.c` (toolchain installed at `~/.local/opt/cosmocc`, on the PATH; download at <https://github.com/jart/cosmopolitan/releases>) |
| `strix-serve/` | Python prototype of `strix-serve` (reference, not maintained) |
| `tools/gguf_fix_dims.py` | patches the header of GGUF files with 4D tensors (see [custom models](#custom-models-not-installed-with-gufo-stack-install)) |
| `completion.zsh` | zsh completion |
| `contexts` | context remembered per model |
| `.env` | **secrets**: do not share |
| `db.env`, `litellm.env`, `webui.env`, `litellm.yaml` | regenerate themselves; do not edit |
| `model`, `extra` | main model and extra instances |
| `chat` | whether the chat (Open WebUI) starts (`on`/`off`) |
| `lan` | whether ports are published on the local network or localhost only (`on`/`off`) |
| `engine`, `halo-model`, `served`, `npu`, `port` | strix-serve state: engine, Halogen model, served name, NPU and port |
| `components`, `profiles` | which stack pieces are on, and the startup profiles |
| `~/.config/containers/systemd/stack*` | generated services |
| `~/gufo/models` | downloaded models |
| `~/halogen-models` | Halogen weights (downloaded on the first start) |
| `stack-db`, `stack-webui` volumes | LiteLLM and chat data |
