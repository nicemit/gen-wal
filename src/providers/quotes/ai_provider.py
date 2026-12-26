import importlib
from src.providers.base import QuoteProvider, register_provider, get_provider

class AIQuoteProvider(QuoteProvider):
    def __init__(self, config):
        self.config = config

    @classmethod
    def name(cls):
        return "ai"

    def generate(self, seed: int, env: dict, theme_hints: dict):
        from src.ai_setup import missing_key_reason, provider_config, redact

        base = self.config.get("ai", {}) if "ai" in self.config else self.config
        ai_config = provider_config(base)
        reason = missing_key_reason(ai_config)
        if reason:
            print(f"ℹ️ AI quotes skipped: {reason}. Using the bundled quotes.")
            return get_provider('quote', 'csv', self.config).generate(seed, env, theme_hints)
        try:
            style_desc = theme_hints.get("quote_style", "abstract")
            prompt = f"Generate a short motivational quote. Style: {style_desc}. Tone: concise. Length: one sentence."
            backend = ai_config["backend"]
            try:
                mod = importlib.import_module(f"src.providers.images.ai.{backend}")
            except ImportError as e:
                raise ValueError(f"Failed to load AI text backend '{backend}': {e}")
            if not hasattr(mod, "generate_text"):
                raise ValueError(f"AI backend '{backend}' cannot generate quotes")
            return mod.generate_text(prompt, seed, ai_config)
        except Exception as e:
            print(f"⚠️ AI Quote Generation Failed: {redact(e, [self.config, ai_config])}. Falling back to CSV provider.")
            fallback_prov = get_provider('quote', 'csv', self.config)
            return fallback_prov.generate(seed, env, theme_hints)

# Explicitly register with origin "ai"
register_provider("quote", AIQuoteProvider, origin="ai")
