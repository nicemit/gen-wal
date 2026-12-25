# AI Providers

AI is optional in Gen-Wal. It can generate the **background image** (and, for
configs without content sources, a legacy quote). Your goals, reminders and
other content are never sent to an AI service: all text is rendered locally by
the Pillow composition engine after the background is created.

## Without an API key

Gen-Wal is fully usable without a key, and that is the default:

| Feature | Without a key |
| :--- | :--- |
| Backgrounds | Local generators (`mesh` by default; also `gradient`, `noise`, `flow`, `voronoi`, `aurora`, `waves`, `ribbons`, `reaction`), your own image, or your current desktop wallpaper |
| Content (goals, reminders, intentions) | Works; content is always local |
| Legacy quotes | Bundled quote list (`csv`) |
| Composition, presets, layout controls | Works |
| Catalog, preview, apply, restore, refresh | Works |
| Auto-compose | Works |
| MCP server | Works (optional install) |
| AI backgrounds and AI quotes | Need a key (or a local `openai_compatible`/`ollama` server) |

The installer only asks for a key on first install and accepts an empty answer.
If an `ai` provider is selected but no key is configured (or only a placeholder
such as `YOUR_OPENROUTER_API_KEY`), Gen-Wal prints a one-line notice and uses
the local providers without contacting the AI service.

## Enabling AI later

```bash
genwal ai enable --key sk-or-...      # OpenRouter key from https://openrouter.ai/keys
genwal ai status                      # What is enabled and whether a key is set
genwal ai disable                     # Back to local images and quotes (--forget-key removes the key)
```

`genwal ai enable` stores the key in `~/.config/genwal/config.json`, sets
`image_provider` and `quote_provider` to `ai` (use `--images-only` or
`--quotes-only` for one of them), and picks a current free OpenRouter text
model (and a free image model when one is offered). It refuses to enable AI if
no key is available. Other options: `--backend openai|openai_compatible|ollama`,
`--no-model-lookup`, and `--key -` to read the key from standard input. You can
also keep the key in `OPENROUTER_API_KEY` (or `OPENAI_API_KEY`) instead of the
config file. To pass a key to a fresh install, set `OPENROUTER_API_KEY` when
running the installer.

## Activating AI backgrounds manually

The same result in `~/.config/genwal/config.json`:

```json
{
    "image_provider": "ai",
    "ai": {
        "backend": "openrouter",
        "api_key": "sk-or-...",
        "image_model": "bytedance-seed/seedream-5-0-flash"
    }
}
```

If the backend is missing, misconfigured, has no key, or a request fails,
Gen-Wal falls back to the local `mesh` provider. Generated AI images are cached
in `~/.cache/genwal/ai/` per seed and backend.

## Prompt generation

You do not write prompts. `src/ai_prompt.py` builds the image prompt from the
run's color palette (including hex codes) and the active theme's style hints.
Personal content is not part of the prompt.

## Supported backends

| `ai.backend` | Images | Text (legacy quotes) |
| :--- | :--- | :--- |
| `openrouter` (default) | Yes | Yes |
| `openai` | Yes | Yes |
| `openai_compatible` | Yes | Yes |
| `ollama` | Yes | No |
| `gemini` | Not implemented | No |
| `anthropic` | Not implemented | No |

### OpenRouter

A single API key covers text and images:

- Text: `POST https://openrouter.ai/api/v1/chat/completions`
- Images: `POST https://openrouter.ai/api/v1/images`

```json
{
    "image_provider": "ai",
    "quote_provider": "ai",
    "ai": {
        "backend": "openrouter",
        "api_key": "sk-or-...",
        "model": "google/gemma-4-31b-it:free",
        "image_model": "bytedance-seed/seedream-5-0-flash"
    }
}
```

`model` is used for quote text and `image_model` for backgrounds. You can omit
`api_key` if `OPENROUTER_API_KEY` is set in the environment. The aspect ratio
is derived from the configured `resolution`.

OpenRouter offers free text models (IDs ending in `:free`), which
`genwal ai enable` selects automatically. Free image models are only sometimes
offered; when none are available the configured low-cost image model is kept.
Check current models at https://openrouter.ai/models.

```bash
genwal config set ai.api_key 'sk-or-...'
genwal config set ai.model 'google/gemma-4-31b-it:free'
genwal config set ai.image_model 'bytedance-seed/seedream-5-0-flash'
```

### OpenAI

```json
{
    "image_provider": "ai",
    "ai": {
        "backend": "openai",
        "api_key": "sk-...",
        "model": "dall-e-3"
    }
}
```

You can omit `api_key` if `OPENAI_API_KEY` is set in the environment.

### Local servers (LM Studio and other OpenAI-compatible APIs)

Any server that exposes an OpenAI-compatible API can be used:

```json
{
    "image_provider": "ai",
    "ai": {
        "backend": "openai_compatible",
        "base_url": "http://localhost:1234/v1",
        "model": "flux-image-v1"
    }
}
```

For LM Studio, make sure the local server is started. Ollama can be used
through the `ollama` backend for images, or through `openai_compatible` with
`base_url` set to `http://localhost:11434/v1` if your setup exposes an
image-capable endpoint.

### Gemini and Anthropic

`gemini` and `anthropic` are placeholder modules that raise
`NotImplementedError`; selecting them falls back to `mesh`. They are kept as
starting points for anyone who wants to add those SDKs locally
(`src/providers/images/ai/`).
