# AI Providers

AI is optional in Gen-Wal. It can generate the **background image** (and, for
configs without content sources, a legacy quote). Your goals, reminders and
other content are never sent to an AI service: all text is rendered locally by
the Pillow composition engine after the background is created.

## Activating AI backgrounds

Set `image_provider` to `"ai"` and configure an `"ai"` block in
`~/.config/genwal/config.json`. OpenRouter is the default backend in
`config.example.json`, and the installer offers to store an OpenRouter key.

```json
{
    "image_provider": "ai",
    "ai": {
        "backend": "openrouter",
        "api_key": "YOUR_OPENROUTER_KEY",
        "image_model": "bytedance-seed/seedream-5-0-flash"
    }
}
```

If the backend is missing, misconfigured, or a request fails, Gen-Wal prints a
warning and falls back to the local `mesh` provider. Generated AI images are
cached in `~/.cache/genwal/ai/` per seed and backend.

To never contact an AI service, use a procedural provider:

```bash
genwal config set image_provider mesh
```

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
        "api_key": "YOUR_OPENROUTER_KEY",
        "model": "google/gemma-4-31b-it:free",
        "image_model": "bytedance-seed/seedream-5-0-flash"
    }
}
```

`model` is used for quote text and `image_model` for backgrounds. You can omit
`api_key` if `OPENROUTER_API_KEY` is set in the environment. The aspect ratio
is derived from the configured `resolution`.

OpenRouter offers free text models (IDs ending in `:free`), which the installer
selects automatically. Free image models are only sometimes offered; when none
are available the installer selects a low-cost image model. Check current
models at https://openrouter.ai/models.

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
        "api_key": "YOUR_API_KEY",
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
