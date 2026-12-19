# LLM Benchmark v0.1 — 8 GB の Pi でどこまで動くか

2026-12-13 · 既存記録からの整理 · [開発記録](../development/README.md)

**English summary.** Gemma 3 4B completed the 12-case pilot. Gemma 3n E4B hit the swap guard before its first response. Four smaller models completed the pilot. With LFM, schema compliance changed from 0/11 to 11/11 when we switched to a manually rendered template and raw generation. Valid JSON still contained invented details.

## 目的と仮説

家庭の短い会話から予定や記憶を整理できるか、Piで対話に必要な速度とメモリ余力を得られるかを調べた。小型化により待ち時間を短縮でき、JSON Schemaで後段が扱える候補を得られると仮定した。

## 実測条件と読み方

Pi 5 8 GB、ARM64 CPU、Ollama 0.30.8、Q4_K_M。コンテキスト4096、4スレッド、temperature 0、seed 42、同時1モデル。架空の[12件](../../benchmarks/llm/cases.json)を各1回。先頭2要求を速度集計から除外した。TTFTは最初の非空本文まで。時間と生成速度は中央値。RAMはOS全体の最小利用可能MiB、温度は最高℃で、両者は起動時を含む。JSONは自由会話を除く11件の形式一致。

| 開始 JST・モデル（ID先頭） | TTFT秒 | 完了秒 | token/s | RAM | ℃ | JSON |
|---|---:|---:|---:|---:|---:|---:|
| 00:25:14 Gemma 3 4B a2af6cc3eb7f | 2.77 | 7.56 | 4.51 | 3332 | 48.5 | 11 |
| 00:28:19 Gemma 3n E4B 15cb39fd9394 | — | — | — | 1242 | 40.8 | — |
| 00:47:24 Gemma 3 1B 97558784bdc9 | 1.40 | 2.73 | 11.57 | 6194 | 46.85 | 11 |
| 00:49:23 LFM2.5-1.2B-JP-202606 cb967c9bd843 chat | 1.25 | 5.89 | 12.20 | 6595 | 49.05 | 0 |
| 00:51:18 同じLFM raw | 1.32 | 3.67 | 12.78 | 6631 | 50.7 | 11 |
| 00:52:48 Granite 4 Micro 89962fcc7523 | 1.48 | 5.66 | 5.03 | 4918 | 55.1 | 11 |
| 00:55:17 LLM-jp 3.1 1.8B instruct4 8f80dcfa7c40 | 0.59 | 2.91 | 9.57 | 5562 | 53.45 | 11 |

## 中断と互換性

- Gemma 3 4B は初回応答開始21.34秒、完了23.82秒。複合抽出は30.49秒で、発言者を受診者と推測した。モデルを常駐させる効果は未検証。
- Gemma 3n E4B は初回ロード19.5秒でSwap増加138 MiBがガードの128 MiB以上に達し中断した。開始時の利用可能RAMは7566 MiB。品質と生成速度は未測定。モデルの削除や閾値緩和をせずに終了した。
- LFM の通常のチャット経路では会話文が返った。同一モデルで公式ChatMLを組み立て、raw生成に切り替えると形式が一致した。APIとテンプレート適用方法を同時に変えたため、原因箇所は未特定。00:51:01 はモデル常駐中の事前確認で停止し、設定ファイルだけが残るため集計外。
- LLM-jp は固定序文を使うため共通指示をユーザー入力の先頭に配置。GemmaとGraniteは配布版のチャット形式を使用。この違いを後に [Model Adapter](../../benchmarks/llm/adapter.py) に集約した。

## 品質と限界

| モデル | 発言 /4 | 抽出 /3 | 曖昧性 /2 | 記憶 /2 |
|---|---:|---:|---:|---:|
| Gemma 4B | 3 | 1 | 1 | 1 |
| Gemma 1B | 2 | 0 | 1 | 2 |
| LFM raw | 1 | 0 | 1 | 2 |
| Granite | 2 | 0 | 0 | 2 |
| LLM-jp | 3 | 0 | 1 | 1 |

抽出はタイトル以外の項目一致。初回の出力を見て「まで」「までに」の除去を追加し再採点した。Gemma 1Bは明示呼び出しを見送り、Graniteは全件参加を選んだ。LFMは口論への参加、LLM-jpは原文にない時刻の追加があった。基準時刻の混入は仮説。自由会話は1問、一部の測定は別モデル取得と重なった。トークン単位もモデル間で異なる。これらの結果から、次に[ハーネスで補える範囲](llm-v02.md)を調べた。

## 再現と証跡

[実行手順](../../benchmarks/llm/README.md)のv0.1と小型モデル比較を参照。E4B再実行には同じメモリ負荷が伴う。手元の results/ 配下で開始時刻とIDを照合し、manifest.json、responses.jsonl、resources.jsonl、errors.jsonl、summary.json の存在する分を参照した。ケースのハッシュは一致。測定時の run.py と現行版のハッシュは異なり、当時の完全なソース一式の復元は未確認。再試行は別の実行として記録する。
