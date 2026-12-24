# AI Providers

Gen-Wal supports **Bring Your Own AI** for image generation. It acts as a universal client that dynamically translates themes, quotes, and palettes into cohesive text-to-image prompts.

## Activating AI Generation

AI generation uses the `"ai"` provider for quotes and images, configured by an `"ai"` block in `~/.config/genwal/config.json`. OpenRouter (`"backend": "openrouter"`) is the default backend in `config.example.json`.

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

## Prompt Generation

You do not need to write prompts manually. The AI dispatcher uses a centralized prompt builder (`src/ai_prompt.py`) that observes the deterministic seed pipeline. It automatically constructs prompts by combining:
1. The deterministic quote for the day.
2. The exact color palette (including hex codes) chosen for the run.
3. The layout and style hints defined by your active Gen-Wal theme.

## Supported Backends

### Local AI (Ollama / LMStudio)

You can run entirely local AI image generation models (like FLUX or Stable Diffusion wrappers) that provide an OpenAI-compatible API endpoint.

**Config Example:**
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

*Note: For LMStudio, ensure the local server is started. For Ollama, you may need a specialized proxy bridging images, although `base_url` can be pointed to `http://localhost:11434/v1`.*

### OpenAI (DALL-E)

Uses standard OpenAI REST APIs.

**Config Example:**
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
*(You can also omit `api_key` if you have `OPENAI_API_KEY` set as an environment variable.)*

### OpenRouter

OpenRouter is the default backend for both quotes (text) and images. A single API key covers both APIs:

- Text: `POST https://openrouter.ai/api/v1/chat/completions`
- Images: `POST https://openrouter.ai/api/v1/images`

**Config Example:**
```json
{
    "image_provider": "ai",
    "quote_provider": "ai",
    "ai": {
        "backend": "openrouter",
        "api_key": "YOUR_OPENROUTER_KEY",
        "model": "google/gemini-2.5-flash-lite",
        "image_model": "bytedance-seed/seedream-4.5"
    }
}
```
`model` is used for quote text, `image_model` for wallpapers. You can omit `api_key` if `OPENROUTER_API_KEY` is set in the environment. `aspect_ratio` is derived from the configured `resolution`.

### Gemini & Anthropic
We ship provider configuration stubs for Gemini and Anthropic. At present, these usually require dedicated SDKs rather than the generic `.generate_image` flow. Advanced users can modify `src/providers/images/ai/gemini.py` locally if using the `google-generativeai` SDK.
