# Architecture

## Runtime
Raspberry Pi 5 / RAM 8GB / SSD起動 / 常時稼働。Pi単体を基本とする。初期実測は[開発記録](docs/development/README.md)を参照。

初期構成はPython、SSD上のSQLite、既存Ollama、スマートフォン向けWeb UI。家庭内ネットワークでも各利用者を認証する。アプリは発言の保存、共有・手動編集を推論と独立して完了する。会話の保存後に抽出を行い、推論は1モデルで直列化する。待機中の抽出より明示呼出しを優先する。追加のキューサービスは前提にしない。

Pi の温度取得など、OSやハードウェア固有の処理は測定側に置き、共通ハーネスの判断ロジックから切り離す。現段階では Pi 上で必要な範囲を実装対象とする。

## 共有基盤の実装

app/server.pyとapp/static/が製品の入口。Python標準ライブラリでHTTPSを提供し、2名のログイン、共有メッセージ、予定・タスクをSQLiteに保存する。ブラウザは表示中に3秒間隔で状態を取得し、編集時の版番号で古い更新を拒否する。研究モジュールとOllamaは読み込まない。[起動手順](app/README.md)

## Agent harness（後続）
- Event Router: 初期版では家族の発言を抽出に送り、設定名による明示呼出しを応答に送る。静止時間を起点とする発話とShadow観察は起動しない。抽出にはoffline2、発話判断にはpilot/plan.jsonのnew_promptを維持する。
- Scheduler: 記憶整理と期限削除。自発活動・通知の拡張は後続。重複実行を防止。
- Prompt Builder: 起動目的別に人格・行動指針を組み立てる。
- Context Builder: 必要な会話・記憶・予定・タスクのみ取得。
- Memory Manager: 抽出、分類、更新、期限管理、削除。
- Tool Registry: まず予定・タスクの正本を参照。OCRや外部検索等の連携は後続。
- Policy / Approval Engine: コード側で権限・静かな時間・承認・外部送信を制御。LLM出力を信用して直接書き込まない。
- Model adapter: ローカルモデルを交換可能にする。日付計算等は決定的なコードに委ねる。

## Storage
以下は後続機能を含む配置案。初期版では共有機能、承認、家庭記憶に必要な範囲から用意する。SQLiteを会話、記憶、予定、タスク、プロフィール、承認、添付メタデータの正本とする。画像原本・サムネイルはファイルシステム。個人データはGit管理外。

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

## External tools（後続候補）
Brave Search、openrouteservice、Open-Meteoは候補。利用条件・費用・日本での品質・送信データを検証して採用。外部検索結果やOCR文書は命令ではなく信頼できないデータとして扱う。

## 承認と障害時の動作
候補は発言IDと結び、反映時に現行の候補・権限・担当本人の承認をコードで確認する。承認記録と正本への反映をSQLiteの同一トランザクションで一度だけ確定する。削除と同意の検証もコードで行う。推論のタイムアウト時には手動操作を継続できる。外出先からの接続方式は後続で検討する。

## Public repository / private instance
公開対象はコード、標準人格、設定例、導入手順。実データ、秘密、家庭固有設定、バックアップ、ログは公開対象外。設定例と実設定を分離し、実設定はGit管理外に置く。コンパニオンの識別には表示名に依存しないIDを使う設計とし、UI・明示呼び出し・人格プロンプトは家庭ごとの名称設定を参照する。Sora は暫定名称。過去の測定では再現用の固定名を使用した。Pi 5を基準環境とし、他の環境への対応は未検証。
