# 外部コンポーネントとモデルの利用条件

2026-12-14 確認。PATOMA のオリジナルのコード、文書、架空ケースは [Apache License 2.0](LICENSE) で提供します。外部の実行環境、モデル本体、変換版には各提供元の条件が適用されます。このリポジトリには外部のバイナリやモデルの重みを含めていません。

## 実行環境

- ベンチマークは Python 3.13 の標準ライブラリとリポジトリ内のモジュールを使用します。Python の配布には PSF License と同梱物ごとの条件があります。[Python のライセンス](https://docs.python.org/3.13/license.html)
- Ollama 0.30.8 は別途運用するローカルサービスです。Ollama 本体は MIT License。組み込まれた推論エンジンや配布物の条件は、再配布時に対象版で確認してください。[Ollama LICENSE](https://github.com/ollama/ollama/blob/v0.30.8/LICENSE)

## 検証したモデル

下表は使用した Q4_K_M 版の参照先です。変換元と配布元の両方を確認してください。タグは更新され得るため、実験記録にはIDも残します。

| モデル | 配布元・条件 | 利用時の確認事項 |
|---|---|---|
| Gemma 3 1B / 4B、Gemma 3n E4B | [1B](https://ollama.com/library/gemma3:1b)・[4B](https://ollama.com/library/gemma3:4b)・[E4B](https://ollama.com/library/gemma3n:e4b) | [Gemma Terms of Use](https://ai.google.dev/gemma/terms) と禁止用途を確認。配布やホスト提供時は該当版の通知・利用制限の継承条件も確認する。 |
| LFM2.5-1.2B-JP-202606 | [Liquid AI 公式GGUF](https://huggingface.co/LiquidAI/LFM2.5-1.2B-JP-202606-GGUF) | [LFM License 1.0](https://huggingface.co/LiquidAI/LFM2.5-1.2B-JP-202606/blob/main/LICENSE) は商用利用に年商1,000万米ドルを基準とする条件を設けている。商用提供前に主体、閾値、追加許諾の要否を確認する。 |
| LLM-jp 3.1 1.8B instruct4 | [LLM-jp 原版](https://huggingface.co/llm-jp/llm-jp-3.1-1.8b-instruct4)・[mmnga GGUF](https://huggingface.co/mmnga/llm-jp-3.1-1.8b-instruct4-gguf) | 両カードとも Apache-2.0。再配布時は原版と変換版の表示、変更表示、同梱された通知を確認する。 |
| Granite 4.0 Micro | [IBM 原版](https://huggingface.co/ibm-granite/granite-4.0-micro)・[Ollama 版](https://ollama.com/library/granite4:micro) | Apache-2.0。再配布時は対象配布物のライセンスと帰属表示を保持する。 |

[Model Adapter](benchmarks/llm/adapter.py) は一往復の入力形式を Python で構成します。LFM の制御記号と LLM-jp の固定序文・区切りの出典は [Liquid AI のテンプレート](https://huggingface.co/LiquidAI/LFM2.5-1.2B-JP-202606/blob/main/chat_template.jinja) と [LLM-jp のトークナイザー設定](https://huggingface.co/llm-jp/llm-jp-3.1-1.8b-instruct4/blob/main/tokenizer_config.json) です。各モデル名は検証対象の識別に使用しています。

現時点で引き継ぎが必要な第三者の NOTICE は確認されていません。配布に依存物やモデルを加える場合は、該当する版の権利表示・ライセンス全文・NOTICE・変更表示を改めて点検します。設計文書にある将来の技術候補は採用時に確認します。
