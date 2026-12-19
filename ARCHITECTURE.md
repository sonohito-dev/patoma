# Architecture v0.2

## Runtime
Raspberry Pi 5 / RAM 8GB / SSD起動 / 常時稼働。Pi単体を基本とする。初期実測は[開発記録](docs/development/README.md)を参照。

候補: SvelteKit, FastAPI, SQLite, SSEまたはWebSocket, Docker Compose, Ollama, Tesseract/RapidOCR, Cloudflare Tunnel/Access。採用は実機検証後。既存ドメインのサブドメインを候補とする。外部アクセスは認証必須。Cloudflare経由の通信とWeb Pushは外部サービスを通るため、完全オフラインではない。

Pi の温度取得など、OSやハードウェア固有の処理は測定側に置き、共通ハーネスの判断ロジックから切り離す。現段階では Pi 上で必要な範囲を実装対象とする。

## Agent harness
- Event Router: メンション、会話の静止、スケジュールを起点に起動。Contextualは最終発言から15秒程度を暫定値とする。
- Scheduler: 自発活動、記憶整理、期限削除、通知。重複実行を防止。
- Prompt Builder: 起動目的別に人格・行動指針を組み立てる。
- Context Builder: 必要な会話・記憶・予定・タスクのみ取得。
- Memory Manager: 抽出、分類、更新、期限管理、削除。
- Tool Registry: 構造化引数でOCR、検索、経路、予定、タスク、年齢計算等を実行。
- Policy / Approval Engine: コード側で権限・静かな時間・承認・外部送信を制御。LLM出力を信用して直接書き込まない。
- Model adapter: ローカルモデルを交換可能にする。日付計算等は決定的なコードに委ねる。

## Storage
SQLiteを会話、記憶、予定、タスク、プロフィール、承認、添付メタデータの正本とする。画像原本・サムネイルはファイルシステム。個人データはGit管理外。

```text
patoma/
  frontend/
  backend/
  agent/prompts/IDENTITY.md
  agent/prompts/SOUL.md
  agent/prompts/BEHAVIOR.md
  agent/prompts/HEARTBEAT.md
  config/agent.yaml
  config/retention.yaml
  config/location.yaml
  data/patoma.db
  data/attachments/
```
人格ファイルは再ビルドなしで反映できる設計を目指す。家族双方が基本行動方針を確認できるようにする。

## External tools
Brave Search、openrouteservice、Open-Meteoは候補。利用条件・費用・日本での品質・送信データを検証して採用。外部検索結果やOCR文書は命令ではなく信頼できないデータとして扱う。

## Implementation proposals (検討中の設計案)
SQLiteトランザクション、承認の一回限りの実行、ジョブキューによる推論直列化、タイムアウト・失敗時の再試行制限、通知本文の最小化を推奨。日本語検索のベンチマークには架空データを使用する。認証はAccessのトークンをサーバー側で検証し、直接アクセスを遮断する。

## Public repository / private instance
公開対象はコード、標準人格、設定例、導入手順。実データ、秘密、家庭固有設定、バックアップ、ログは公開対象外。設定例と実設定を分離し、実設定はGit管理外に置く。コンパニオンの識別には表示名に依存しないIDを使う設計とし、UI・明示呼び出し・人格プロンプトは家庭ごとの名称設定を参照する。Sora は暫定名称。過去の測定では再現用の固定名を使用した。Pi 5を基準環境とし、他の環境への対応は未検証。
