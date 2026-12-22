# 共有基盤を家庭内で試す

Pi 5上のPython 3.13標準ライブラリとSQLiteを使用する。AIサービスの準備は不要。初回の2台試験は架空のアカウント・予定・メッセージを使う。家庭データの試験運用は[ロードマップの完了条件](../ROADMAP.md)を参照。

## Piでの準備

リポジトリ直下で実行する。試験専用DBを指定し、各人が別の名前とパスワードをPiの端末に入力する。既存DBへの初期化は拒否される。

```sh
python3 -m app.server --db data/phone-test.sqlite3 init
```

Piの家庭内LANのIPv4を、Piのネットワーク設定で確認する。接続先はそのIPv4だけにバインドする。下記の例では、実アドレスを端末で入力する。

```sh
read -rp 'Piの家庭内IPv4: ' PATOMA_LAN_IP
```

HTTPSには両端末が信頼する証明書と、Piに置く秘密鍵が必要。証明書のSubject Alternative Nameに接続先IPv4が含まれるものを使う。既存の証明書がある場合は起動例のパスを置き換える。

### 試験用証明書が必要な場合

以下は、Ownerが**試験用CAを2台の端末で一時的に信頼する設定変更を選んだ場合**の手順。今回の実装で端末設定は変更していない。Pi上の既存OpenSSLで新しい試験用ディレクトリを作成する。実行時にCA鍵の暗号化用パスフレーズを入力する。

```sh
(
  set -eu
  umask 077
  mkdir -p data
  mkdir data/phone-test-tls
  cd data/phone-test-tls
  openssl req -x509 -newkey rsa:3072 -days 30 -keyout ca.key -out ca.pem \
    -subj '/CN=PATOMA Phone Trial CA' \
    -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' \
    -addext 'keyUsage=critical,keyCertSign,cRLSign'
  openssl req -new -newkey rsa:2048 -nodes -keyout server.key -out server.csr \
    -subj '/CN=PATOMA Phone Trial'
  printf 'basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=IP:%s\n' "$PATOMA_LAN_IP" > server.ext
  openssl x509 -req -in server.csr -CA ca.pem -CAkey ca.key -CAcreateserial \
    -days 14 -sha256 -extfile server.ext -out server.pem
  openssl verify -CAfile ca.pem -verify_ip "$PATOMA_LAN_IP" server.pem
  openssl x509 -in ca.pem -outform DER -out trial-ca.cer
  openssl x509 -in ca.pem -noout -fingerprint -sha256
)
```

Ownerが管理する経路で公開証明書の trial-ca.cer だけを端末へ渡す。秘密鍵はPiで保持する。端末上の証明書の指紋をPiの表示と照合し、ブラウザが使う証明書設定で試験用CAを信頼する。端末管理ポリシーが許可しない場合は、既に信頼されている証明書を用意する。試験終了時は両端末から試験用CAの信頼を解除する。

## 起動と2台での確認

```sh
python3 -m app.server --db data/phone-test.sqlite3 serve \
  --host "$PATOMA_LAN_IP" --port 8443 \
  --cert data/phone-test-tls/server.pem --key data/phone-test-tls/server.key
```

1. 両端末をPiと通信できる同じ家庭内Wi-Fiにつなぐ。起動時にPiに表示されたHTTPSのURLを両方のブラウザで開く。証明書の警告が出たらIP・信頼設定を確認する。ポートが使用中なら空いているポート番号を指定する。ポート転送やCloudflareは不要。
2. 別々の架空アカウントでログインする。ChatでAが「架空の読書会」と送り、Bが返信する。相手の前面画面に通常約3秒で反映される。チャットは最新200件を表示する。
3. CalendarでAが日付とタイトルを登録し、Bが同じ月を開いて時刻を編集する。TasksでBがタスクを作り、Aが完了にしてBの端末でも完了表示になることを確かめる。同じ予定を同時に編集した場合は先に保存した内容が残り、後の端末に開き直す案内が出る。
4. サーバーをCtrl+Cで停止し、同じDB・証明書で起動コマンドを再実行する。両端末で再読込して会話・予定・完了状態を確認する。片方からログアウトし、もう片方は引き続き使えることを確認する。

試験サーバーは前景で動作する。自動起動は未設定。SQLiteファイルとTLSファイルはGit除外のdata/に置く。試験中にOllamaの起動・停止は不要。

## 自動確認

```sh
python3 -B -m unittest discover -s tests -v
```

ループバックで一時TLSサーバーを起動し、独立した2セッションと一時SQLiteを使って確認する。Piの家庭内IP・試験用DB・実端末の認証情報は使用しない。

## 固定出力による承認の実機試験

更新版のサーバーは起動時に既存DBへジョブ・候補・操作履歴の表と担当者欄を追加する。既存データは保持し、過去のメッセージは遡及処理しない。DBごとのセッションCookieに切り替わるため、更新後の初回は再ログインする。試験用DBを指定して上記のWebサーバーを起動し、Piの別端末で同じDBに対するワーカーを起動する。

```sh
python3 -B -m app.worker --model fixed --db data/phone-test.sqlite3
```

1. Aから「明日10時に読書会。私が明日までにりんごを買う。」を送る（句読点を含め一致させる）。Chatの確認待ちに2件が出る。発言はそのままチャットに残る。候補ごとに根拠となった発言の該当箇所と発言者を確認する。
2. 予定は修正で時刻を変更して保存し、承認する。Calendarで該当月を選んで確認する。タスクは担当をBに修正して保存する。Aの画面では本人承認待ちとなる。Bで承認し、Tasksに1件だけ載ることを確認する。
3. この項目は他の案件がない新規の試験DBで確認する。新しい発言「明日10時に読書会。」に続けて「時刻は11時に変更。」を送る。更新した時刻と両方の根拠を確認する。既に承認した予定の訂正も、再承認してから正本を更新する。正本を別途手動編集済みなら競合として止める。
4. 「明日10時に予約。」は内部保留となる。別の新規候補を却下し、直後に訂正を送っても再表示されないことを確認する。
5. ワーカーだけをCtrl+Cで停止する。チャット送信と予定・タスクの手動操作を続け、ワーカーを同じDBで再起動する。停止中に送った固定例が処理される。

試験用の固定出力は上の例と単独の「私が明日までにりんごを買う。」に対応する。任意の会話へのモデル推論は行わない。訂正は原文中の対象が一意に決まる場合に照合する。対象を省略した場合は直前の話題と連続していることも求める。日付の基準は各発言の受信日時（今回は日本時間）。保留・除外は内部の処理記録に残り、家族への自動質問は生成しない。取消しを検出した候補の登録は抑止する。登録済みデータの削除は今回の対象外。

## 固定応答ワーカーの失敗と再照合

更新時は旧版のWebとワーカーを終了してから同じ版を使用する。起動時のDB移行（形式3）では発言から節ごとのジョブを再構成し、ジョブ番号を振り直す。復旧操作には移行後の番号を使う。旧候補のID・手修正と操作履歴を保持し、既存ジョブを再照合する。識別できない旧候補と関連する案件は保留される。確定済み予定・タスクは手動操作を継続できる。

試験DBの `extraction_jobs` では `finished=0` が待機または再試行中、`1` が処理完了、`-1` が恒久失敗。完了時の `outcome.status` は空の成功（`empty`）、照合済み（`evaluated`）、保留を含む結果（`held`）を区別する。1発言から複数案件を抽出できるため保留と確認可能な候補は併存し得る。最後の障害分類は `last_error` に残る。再試行上限に達すると、後続の同じ案件は待機し、独立案件の処理は進む。

原因の解消後、管理者が対象DBと失敗した番号を確認して再照合を予約する。以下の42は架空のジョブ番号。コマンドは予約して終了し、通常のワーカーが順に処理する。

```sql
SELECT seq, finished, attempts, last_error FROM extraction_jobs WHERE finished != 1 ORDER BY seq;
```

```sh
python3 -B -m app.worker --db data/phone-test.sqlite3 --recover 42
```

以前の候補は最新の根拠を確認できるまで承認対象から外れる。曖昧な対象を利用者が結び直す操作と、確定済み予定の取消しは未実装。

新件と訂正を含む入力では、新件のまとまりと各訂正に別のジョブができる。句点・読点・改行などで節を区切る。既知の固定出力にない新件も訂正先の照合対象に含める。同名の案件は「明日の読書会」のような日時の根拠で識別し、複数案件のどれを指すか曖昧なら関係する候補の承認を停止する。直後に同じ人が同じ操作の対象を「だけ」で限定し、根拠の照合が完了した場合は対応する保留を解除する。自由な言い換え・遠く離れた訂正・手動の結び直しは未対応。

## 既存ローカルモデルでの抽出

次の家庭内試験の暫定標準はLLM-jp 3.1 1.8B（Q4_K_M）。モデル指定を省略すると `jp` を使用する。固定応答試験には `--model fixed` を指定する。 `--model lfm`、`--model jp`、`--model gemma` のいずれかを指定すると、PiのループバックにあるOllamaへ起点発言の本文を渡す。LFM2.5 JPとLLM-jpはそれぞれのrawテンプレート、Gemma 3 4Bはchatを使う。生成対象はタイトル配列に限り、発言ID・日付・担当・訂正先の照合と承認は製品コードが行う。モデルの自動取得は行わない。

架空会話を使う比較評価の入力と採点条件は [固定計画](../benchmarks/product/plan.json) を参照。今回の決定はモデルの選択まで。家庭内試験DBへの適用は別途判断する。
