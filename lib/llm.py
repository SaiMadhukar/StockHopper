"""lib/llm.py - model client with RAM discipline and retry-on-validation-failure."""
from __future__ import annotations
import json, subprocess, time
from dataclasses import dataclass
import httpx

@dataclass
class ModelCfg:
    base_url: str; name: str; temperature: float = 0.0
    max_tokens: int = 3000; timeout_s: int = 180

class LLM:
    def __init__(self, cfg: ModelCfg):
        self.cfg = cfg

    def chat(self, system: str, user: str) -> str:
        payload = {"model": self.cfg.name, "temperature": self.cfg.temperature,
                   "max_tokens": self.cfg.max_tokens,
                   "messages": [{"role": "system", "content": system},
                                {"role": "user", "content": user}]}
        r = httpx.post(f"{self.cfg.base_url}/chat/completions",
                       json=payload, timeout=self.cfg.timeout_s)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]

    def chat_validated(self, system: str, user: str, validator, retries: int = 2) -> str:
        """Retry with the validator's own errors fed back as correction context."""
        last = ""
        for attempt in range(retries + 1):
            out = self.chat(system, user if attempt == 0 else
                            f"{user}\n\nYour previous attempt failed validation:\n{last}\n"
                            f"Fix ONLY these issues. Do not change anything else.")
            errs = validator(out)
            if not errs:
                return out
            last = "\n".join(f"- {e}" for e in errs[:10])
        raise RuntimeError(f"validation failed after {retries+1} attempts:\n{last}")

def unload_mlx_server(port: int) -> None:
    """RAM discipline: free the extractor before loading the reasoner."""
    subprocess.run(["pkill", "-f", f"mlx_lm.server.*{port}"], check=False)
    time.sleep(2)
