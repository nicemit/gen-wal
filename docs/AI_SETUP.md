# Image Providers

Gen-Wal generates the wallpaper background with an image provider and then
renders your text locally with Pillow. Your goals, reminders and other content
are never sent to an image service.

| Provider | Key | What you get |
| :--- | :--- | :--- |
| **OpenRouter** (default) | Required | The configured image model (default `bytedance-seed/seedream-5-0-flash`), the nearest supported aspect ratio, up to the `2K` tier |
| **Pollinations** | Optional | Without a key: free tier, 1024 px on the long edge (upscaled), a small watermark, about one image every 45 s. With a key: up to 2048 px |
| **Local procedural** | None | `mesh`, `gradient`, `noise`, `flow`, `voronoi`, `aurora`, `waves`, `ribbons`, `reaction`, generated on your computer |
| OpenAI, OpenAI-compatible server, Ollama | Required / optional / none | Other adapters behind the same interface |

Your own image files and your current desktop wallpaper work as backgrounds
with every provider and need no key.

## One configuration file

Provider selection, API keys and provider settings are stored only in
`~/.config/genwal/config.json`. Gen-Wal does not read environment variables
such as `OPENROUTER_API_KEY` or `POLLINATIONS_API_KEY`, and there is no `.env`
file. The CLI, the scheduled systemd run and the MCP server all read this file,
so a change made with `genwal ai ...` applies everywhere at once.

The directory is kept at mode `0700` and the file at `0600`. Changes are
written atomically under a lock, and updating one setting never touches the
stored keys. `genwal ai status`, `genwal config get` and the MCP tools never
show a key, and provider error messages have stored keys removed.

## Choosing a provider during installation

The interactive installer asks three things:

1. Whether to install MCP support for AI agents.
2. Which image provider to use: OpenRouter (default), Pollinations, or local
   procedural backgrounds.
3. The API key for that provider. Input is hidden, and you can press Enter to
   skip. For Pollinations the key is optional.

The key is read by Gen-Wal itself and written straight to the config file. It
is never passed as a command-line argument or through an environment variable.
Non-interactive installs (`--yes`, or no terminal) select OpenRouter on a fresh
install, or `--provider openrouter|pollinations|local` if given. Upgrades keep
your provider and keys.

## Managing providers and keys later

```bash
genwal ai status                              # provider, models, key state, problems, fallback
genwal ai configure                           # the installer's provider + key questions
genwal ai provider openrouter                 # switch provider (all stored keys are kept)
genwal ai provider pollinations
genwal ai provider local                      # local procedural backgrounds
genwal ai model                               # the selected provider's image and text models
genwal ai model --list                        # current image models from the provider's catalog
genwal ai model google/gemini-3.1-flash-image # use another model (checked against the catalog)
genwal ai model flux --provider pollinations  # set another provider's model
genwal ai model --reset                       # back to the default model
genwal ai model --text --list                 # text models for AI quotes (OpenRouter)
genwal ai model google/gemma-4-31b-it:free --text
genwal ai key set --provider openrouter       # add or replace a key (prompted, not echoed)
genwal ai key set --provider pollinations
genwal ai key remove --provider openrouter    # delete a key; the provider stays selected
genwal ai enable [--provider NAME]            # use AI for images (and quotes where supported)
genwal ai disable [--forget-key]              # local backgrounds and bundled quotes; keys kept
```

- `key set` prompts without echo. For scripts, pipe the key in with
  `--stdin`, for example `pass show openrouter | genwal ai key set --provider openrouter --stdin`.
  Keys are not accepted as command-line arguments (`genwal config set ...api_key`
  is refused) because they would end up in your shell history.
- Each provider keeps its own key, so switching back and forth never asks for a
  key again.
- Removing a key never switches provider. If the selected provider then has no
  key, `genwal ai status` says so and tells you the command to fix it.
- Switching to a provider that has no key is allowed. `ai provider` warns and
  shows the command to add the key.

`genwal ai status` names the provider and the model behind each job:

```text
  Images           : OpenRouter · bytedance-seed/seedream-5-0-flash
  Text model       : OpenRouter · google/gemma-4-31b-it:free (not used; AI quotes are off)
  Quotes           : bundled quote list (csv)
  Credentials      : OpenRouter API key set (required)
  ...
  Providers:
   * openrouter         OpenRouter                     key set (required)
       image bytedance-seed/seedream-5-0-flash · text google/gemma-4-31b-it:free
     pollinations       Pollinations                   no key (optional)
       image flux
     openai             OpenAI                         no key (required)
       image dall-e-3 · text gpt-4o-mini
```

`genwal providers list` shows the AI services alongside the local patterns,
quote and palette providers, with `*` on the ones in use. Each generation
starts with the same picture:

```text
  ➜ Providers
      Image   : OpenRouter · bytedance-seed/seedream-5-0-flash
      Text    : OpenRouter · google/gemma-4-31b-it:free (not used; AI quotes are off)
      Quotes  : bundled quote list (csv)
      Content : local_json
      Palette : system_theme
```

`genwal preview --provider pollinations` tries another AI service for one run
without changing the config. `genwal doctor` prints the image and quote
sources too, and the catalog stores the label, for example
`background.label: "OpenRouter · bytedance-seed/seedream-5-0-flash"`.

## Choosing the image model

Each provider keeps its own model, so switching providers never loses your
choice. `genwal ai model --list` reads the provider's public catalog:

- **OpenRouter:** text-to-image models that can fill a 16:9 canvas, marked
  `21:9` when they also do ultrawide, with their highest resolution tier.
  The catalog has no prices; see https://openrouter.ai/models?output_modalities=image.
- **Pollinations:** first-party image models. Short aliases such as `flux`
  work. Models marked `paid` need a key with credit, and without a key the
  free endpoint works with `flux`.

`genwal ai model NAME` checks the name against that catalog and suggests close
matches for a typo. `--force` saves a model that isn't listed, such as a private
one. If the catalog can't be reached, the model is saved with a note. OpenAI,
OpenAI-compatible servers and Ollama have no catalog, so their model is saved
as given. The choice is stored in `ai.providers.<name>.image_model` (or
`model` for OpenAI, OpenAI-compatible servers and Ollama), and it applies to
the CLI, the daily run and MCP.

## Choosing the text model

AI quotes (`quote_provider: "ai"`) use a separate text model. Add `--text` to
any `genwal ai model` command to show, list, set or reset it. OpenRouter lists
its text models and marks the free ones. The model is stored in
`ai.providers.openrouter.model`, or `text_model` for OpenAI (default
`gpt-4o-mini`) and OpenAI-compatible servers. A server without a `text_model`
uses its one `model` for both. Pollinations and Ollama only make images here,
so they have no text model.

## When the selected provider is not configured

Gen-Wal never quietly swaps the selected provider for another one.

- **Explicit requests.** A described background (`background.prompt`, from
  MCP or the service API) fails with `image_provider_unavailable` or
  `image_generation_failed`. The error names the provider and says what is
  missing, for example `no OpenRouter API key is configured. Add one with:
  genwal ai key set --provider openrouter`.
- **Unattended runs.** Scheduled and default runs print a one-line notice and
  use the local `mesh` background, so the daily wallpaper still updates. The
  catalog records it: `background.provider` is `mesh`,
  `background.requested_provider` is `ai`, and `background.generation.fallback`
  holds the reason and error code.

`genwal ai status` shows `Local fallback: ACTIVE` while this is happening.

## The configuration model

```json
{
    "image_provider": "ai",
    "ai": {
        "backend": "openrouter",
        "providers": {
            "openrouter": {
                "api_key": "set with genwal ai key set",
                "image_model": "bytedance-seed/seedream-5-0-flash",
                "model": "google/gemma-4-31b-it:free"
            },
            "pollinations": {
                "image_model": "flux"
            }
        }
    }
}
```

- `image_provider: "ai"` uses the provider named in `ai.backend`. A pattern
  name (`mesh`, `waves`, ...) means local procedural backgrounds. This is what
  `genwal ai provider` and `enable`/`disable` change.
- `ai.providers.<name>` holds that provider's key and settings. Change the
  model with `genwal ai model`, and other settings with, for example,
  `genwal config set ai.providers.openrouter.image_resolution 2K`.
- Configs from older versions with a single `ai.api_key` keep working. That key
  belongs to the provider in `ai.backend`. The first `genwal ai` change moves
  it into `ai.providers.<backend>`.

## Prompts

You do not need to write prompts. `src/ai_prompt.py` turns a short description
(or, with none, a seed-chosen subject for the style) into a full prompt:
subject, medium, lighting, depth, palette, a focal point placed away from the
text, a calm area where the text will go, and the aspect ratio. Every prompt
ends with an instruction for background art only: no text, letters, logos,
watermarks, signatures, UI, frames or borders.

Styles: `landscape`, `architecture`, `abstract`, `scifi`, `minimal` (aliases:
`cyberpunk`/`futuristic` → `scifi`, `photo`/`photography`/`nature` → `landscape`,
`city`/`urban` → `architecture`, `art` → `abstract`).

Ask for a described background from MCP or the service API:

```json
{"kind": "generated", "prompt": "fog over a pine valley at dawn", "style": "landscape"}
```

Optional `backend` and `model` override the configured ones for that request.
The override uses that provider's own stored key and settings.

Personal content is never part of the prompt. The only content-derived input is
the layout: which side and height of the frame the text occupies, so the prompt
can ask for negative space there. A description that contains the text of the
wallpaper's own goals, reminders or title is rejected with `ContentError`.

Generated images are cached in `~/.cache/genwal/ai/`, keyed by provider, model,
request size, tier, prompt and seed. AI images are not given the vignette and
grain applied to procedural backgrounds, and they are cover-fitted (cropped,
never stretched) to the target resolution.

## Provider details

Adapters live in `src/providers/images/ai/<name>.py`. Each one declares its
label, whether it needs a key (`AUTH = "required" | "optional" | "none"`) and
its default settings. Each one also handles its own requests, size limits and
API errors. Adding a provider means adding one module and listing it in
`IMAGE_BACKENDS`; wallpaper creation, composition, the CLI and MCP do not change.

| `ai.backend` | Images | Text (legacy quotes) | Key |
| :--- | :--- | :--- | :--- |
| `openrouter` (default) | Yes | Yes | Required |
| `pollinations` | Yes | No | Optional |
| `openai` | Yes | Yes | Required |
| `openai_compatible` | Yes | Yes | Optional |
| `ollama` | Yes | No | None |

### OpenRouter

- Images: `POST https://openrouter.ai/api/v1/images` with
  `ai.providers.openrouter.image_model`.
- Text for legacy quotes: `POST /chat/completions` with
  `ai.providers.openrouter.model`.
- Get a key at https://openrouter.ai/keys.

Image models accept a fixed set of aspect ratios. Gen-Wal requests the closest
one to the target resolution (`21:9` for 3440x1440 and 2048x829, `16:9` for
1920x1080) and a `2K` resolution tier for displays wider than 1400 pixels
(`1K` otherwise), then cover-fits the result. You can override this with
`aspect_ratios` (a list) or `image_resolution` (`1K`, `2K` or `4K`) in the
provider block. If a model rejects the resolution field, the request is retried
without it. `genwal ai enable` picks a current free text model, and a free
image model when one is offered (`--no-model-lookup` skips this). Check current
models at https://openrouter.ai/models.

### Pollinations

- **Without a key:** the free `image.pollinations.ai` endpoint. It is limited
  to 1024 pixels on the long edge (the image is upscaled to your display), may
  add a small watermark, and allows roughly one image every 45 seconds. Gen-Wal
  waits for the rate limit once and records these limitations in
  `background.generation.limitations`, with `tier: "free"`.
- **With a key:** `gen.pollinations.ai` at up to 2048 pixels, recorded as
  `tier: "api_key"`.
- The model is set by `ai.providers.pollinations.image_model` (default `flux`).

### OpenAI

Set the provider with `genwal ai provider openai` and the key with
`genwal ai key set --provider openai`. `model` in `ai.providers.openai` selects
the image model (default `dall-e-3`).

### Local servers (LM Studio, Ollama and other OpenAI-compatible APIs)

```bash
genwal ai provider openai_compatible
genwal config set ai.providers.openai_compatible.base_url http://localhost:1234/v1
genwal config set ai.providers.openai_compatible.model flux-image-v1
```

A key is optional; add one with `genwal ai key set --provider openai_compatible`
if your server needs it. The `ollama` provider uses `http://localhost:11434/v1`
by default and needs an image-capable model.

### Gemini and Anthropic

`gemini` and `anthropic` are placeholder modules that raise
`NotImplementedError`. They are not offered by `genwal ai provider`, and are kept
as starting points for anyone who wants to add those SDKs locally.
