# Phase 1の成果と再現範囲

2026-12-20。Pi 5・8 GBと架空会話で行った研究を、MVP移行時点で整理した。各行の分母と比較条件は異なる。

| 記録 | 得られたことと限界 |
|---|---|
| [v0.1](llm-v01.md)・[v0.2](llm-v02.md) | モデル別テンプレートで形式一致が改善。E4BはSwap増加で応答前に中断。根拠検査では正しい欄まで保留する例があった。 |
| [v0.3](llm-v03.md)・[offline](llm-v03-offline.md) | 発言IDで案件ごとに照合し、保留と質問を分離。初版ではタイトルの言い換え、offlineではかな表記を取りこぼした。 |
| [offline2](llm-v03-offline2.md)・[小規模実モデル検証](llm-v03-pilot.md) | 構造化した固定22問では正しい項目が11→15/16。新規2問×3モデルの同一出力比較では0→7/9、誤提案0。未生成の案件と対象語の脱落が各1件残った。抽出基準は[offline2/policy.py](../../benchmarks/llm/offline2/policy.py)。 |
| [Contextual](llm-v03-contextual.md) | 短い指示で見逃し4/6→2/6、不要介入2/9→4/9。採用見送り。本文には重複提案・話者の取り違えがあり、中断時に生成後保存前の本文1件が欠測。継続分と併記し、欠測の再生成はしていない。 |
| [状態4分類](llm-v03-state.md) | 状態一致6/15、最終一致は直接判断と同じ10/15。見逃し2/6→3/6で採用見送り。維持する発話指示は[pilot/plan.json](../../benchmarks/llm/pilot/plan.json)のnew_prompt。後続実験で保存順を検証したが、以前の欠測は残る。 |

## 読者が再現できる範囲

- **公開ファイルとPython標準ライブラリで確認可能**　モデル接続形式、指示、原文照合、採点処理、架空の既知・開発入力。benchmarks/llmを作業ディレクトリとして、v03.test_policy、offline.test_policy、offline2.test_policy、state_pilot.test_runの単体テストを対象にできる。保存処理のテストには疑似応答を使う。
- **対応するローカルモデルと実行環境が必要**　[v0.3初版の小規模実行](../../benchmarks/llm/v03/README.md)は公開入力で新しい実行を作れる。生成の揺れ、ロード状態、機器条件があり、過去の値との一致は保証されない。v0.1は測定時と現行のスクリプトが異なり、完全な復元は未確認。
- **当時のローカル原本が必要**　元の行を用いた再生、時刻・UID・欠測の照合、当時の集計にはGit除外のresults/配下の出力・manifest等が必要。offline・offline2の評価、pilot・contextual・state_pilotの実行コードには特定の先行実行への参照がある。Contextualの中断・継続は一組で扱う。再集計で書込みがある手順は原本のコピーを使う。
- **新規凍結Holdout**　v03/holdout.jsonは現位置に保全しGit除外。旧来の公開済みholdout.jsonとは別の20問で、公開再現手順の入力から外す。900評価は保留。採用モデル、製品の動作、家庭での負担軽減は未確定。

**English summary.** Phase 1 retained source-grounded extraction and the direct participation prompt. The shorter prompt increased unwanted interventions, and four-state classification missed more requests. Public synthetic cases support policy checks. Historical replay requires private run artifacts. The frozen holdout remains local.
