# PATOMA

A little more room for life. — 暮らしに、もう少し余白を。

**PATOMA（パトマ）** は、家族向けAIコンパニオンの開発と、小型LLM・専用エージェントハーネスの研究を進めるOSSプロジェクトです。家族の会話から予定やタスクを整理し、手入力や管理の負担を減らすことを目指します。AIが変更を提案し、人が内容を確かめて承認します。

**開発初期段階**です。現在の成果は設計仕様と、Raspberry Pi 5 上で小型LLMと専用エージェントハーネスを組み合わせた検証です。Phase 1の研究を区切り、初期MVPの提供範囲と実装順を決定しました。成人2名の認証、家族チャット、共有予定、手動タスク管理の初期実装を追加しました。[家庭内での試験手順](app/README.md)

## 開発方針

- **Build in Public** — 完成前から、設計判断、実験結果、失敗とその後の変更をGitHubで共有する方針です。
- **Local-first / Self-hosted / Privacy-first** — 推論と保存は各家庭の環境を基本とします。外部連携は送信内容を明示し、家庭内データや実設定は各家庭で管理します。検証には架空の会話だけを使います。
- **名称** — 正式プロダクト名は PATOMA（Papa to Mama）。リポジトリ・ディレクトリ・パッケージ名は `patoma`。AIコンパニオンの **Sora（ソラ）は暫定名称（Working Name）** です。各家庭で表示名と呼び出し名を変更できる設計です。商標確認は未完了です。

**Sonohito AI & Development** が PATOMA を開発・管理しています。

## ライセンスと参加方法

PATOMA は [Apache License 2.0](LICENSE)（SPDX `Apache-2.0`）を採用しています。外部LLM、量子化モデル、実行環境には[各提供元の条件](THIRD_PARTY.md)が適用されます。

[貢献方法](CONTRIBUTING.md) · [脆弱性の報告](SECURITY.md) · [ライセンス選定の背景](docs/adr/0003-apache-2.md)

## 研究と設計を読む

共有基盤はPi 5上でAIから独立して動作します。架空の固定出力で、会話から予定・タスクの候補を作り、人が承認する経路を試せます。既存ローカル3モデルによる[製品経路の小規模抽出評価](docs/research/product-extraction-pilot.md)を実施しました。次の家庭内試験の暫定標準はLLM-jp 3.1 1.8Bです。明示呼出しへの実応答は後続工程です。家庭情報の記憶を扱い、Contextualの自発発話は初期無効とします。[初期提供範囲の決定](docs/adr/0007-initial-mvp.md)

- [開発記録と記録方法](docs/development/README.md) · [技術判断の一覧（ADR）](docs/adr/README.md)
- [v0.1 — 予備測定・小型モデル比較・互換性](docs/research/llm-v01.md) · [v0.2 — ハーネス適合性](docs/research/llm-v02.md) · [v0.3 — 小規模動作確認](docs/research/llm-v03.md) · [v0.1・v0.2 の再現手順](benchmarks/llm/README.md)
- [Phase 1の成果と再現範囲](docs/research/phase1.md)
- 初期MVPの設計 — [MVP要件](REQUIREMENTS.md) · [構成案](ARCHITECTURE.md) · [ロードマップ](ROADMAP.md) · [開発指針](AGENTS.md)

## English overview

PATOMA is an early-stage, local-first, self-hosted and privacy-first family AI project. It aims to turn everyday conversations into proposed schedules and tasks that people review and approve. **PATOMA** is the official product name. **Sora** is a working name for a configurable companion.

We plan to build in public, sharing design decisions, experiments and failures while keeping household data private. The repository currently contains a local household web app, specifications, and small-LLM benchmarks with a dedicated agent harness. Sonohito AI & Development develops and maintains PATOMA under the [Apache License 2.0](LICENSE). [External models and runtimes](THIRD_PARTY.md) have their own terms. We are focusing on the self-hosted edition for Raspberry Pi 5. The research reports above include English summaries.
