"""Ollama transport and model-specific single-turn templates."""
MODELS = {
    'jp': 'hf.co/mmnga/llm-jp-3.1-1.8b-instruct4-gguf:Q4_K_M',
    'lfm': 'hf.co/LiquidAI/LFM2.5-1.2B-JP-202606-GGUF:Q4_K_M',
    'gemma': 'gemma3:4b',
}


class ModelAdapter:
    def __init__(self, model, raw=False):
        self.model = model.lower()
        self.raw = raw
        self.endpoint = '/api/generate' if raw else '/api/chat'

    def render(self, system, user):
        if self.model == MODELS['lfm'].lower():
            return (f'<|im_start|>system\n{system}<|im_end|>\n'
                    f'<|im_start|>user\n{user}<|im_end|>\n<|im_start|>assistant\n')
        if self.model == MODELS['jp'].lower():
            return ('以下は、タスクを説明する指示です。要求を適切に満たす応答を書きなさい。'
                    f'\n\n### 指示:\n{system}\n{user}\n\n### 応答:\n')
        raise ValueError('No verified raw template')

    def request(self, system, user):
        if self.raw:
            return dict(raw=True, prompt=self.render(system, user))
        return dict(messages=[dict(role='system', content=system),
                              dict(role='user', content=user)])

    def content(self, chunk):
        return chunk['response'] if self.raw else chunk['message']['content']
