# OpenAI APIキー設定ガイド

このガイドでは、A4図面解析システムでOpenAI APIを使用するための設定方法を説明します。

## 必要な手順

### 1. OpenAI APIキーの取得

1. [OpenAI Platform](https://platform.openai.com/)にアクセス
2. アカウントを作成またはログイン
3. **API Keys**セクションに移動
4. **Create new secret key**をクリック
5. 生成されたAPIキーをコピー（一度しか表示されません）

### 2. APIキーの設定（環境変数を推奨）

システムは環境変数 `OPENAI_API_KEY` を最優先で読み込みます。APIキーをファイルに残さずに済むため、この方法を推奨します。

#### Windows（PowerShell）
```powershell
$env:OPENAI_API_KEY = "your-actual-api-key-here"
```

#### Windows（コマンドプロンプト）
```cmd
set OPENAI_API_KEY=your-actual-api-key-here
```

#### Linux/Mac
```bash
export OPENAI_API_KEY="your-actual-api-key-here"
```

### 3. 設定ファイルで設定する場合

`config.yaml` は初回起動時に自動作成されます。サンプルから作成する場合：

```bash
cp config.yaml.example config.yaml
```

`config.yaml` を編集してAPIキーを設定します（Web UIの「設定 → API設定」からも設定できます）：

```yaml
openai:
  api_key: "your-actual-api-key-here"  # 取得したAPIキーを入力
  model: "gpt-5.5"                     # 画像入力に対応したモデルID
  max_tokens: 8000                     # 出力トークン上限（推論トークンを含む）
```

**⚠️ 重要**: 
- `config.yaml` は `.gitignore` 済みですが、APIキーは秘密情報です。絶対に共有・コミットしないでください
- `temperature` は指定しないでください（推論モデルはデフォルト値以外を受け付けません）
- 提供終了した `gpt-4-vision-preview` が設定されている場合は、自動的にデフォルトモデルで解析します

### 4. モデルの変更

`openai.model` に、画像入力に対応したOpenAIのモデルIDを指定します。利用可能なモデルと料金は[OpenAIのモデル一覧](https://platform.openai.com/docs/models)で確認してください。

### 5. 設定確認

```bash
python main.py status
```

`[API] API設定` の欄に `[OK] OpenAI API: 設定済み` と使用モデルが表示されれば設定完了です。Web UIの「設定 → API設定」の「API接続テスト」で、設定中のモデルが実際に利用できるかを確認できます。

## トラブルシューティング

### よくあるエラー

#### "Invalid API key"
- APIキーが正しく設定されているか確認
- APIキーにタイポがないか確認
- APIキーが有効期限内か確認

#### "Rate limit exceeded"
- APIの使用制限に達している
- しばらく待ってから再実行
- プランのアップグレードを検討

#### "Model not found"
- `openai.model` のモデルIDが正しいか確認
- アカウントでそのモデルが利用可能か確認

### 設定ファイル関連

#### config.yamlが見つからない
```bash
# テンプレートファイルが存在するか確認
ls config.yaml*

# 存在しない場合、新規作成
cp config.yaml.example config.yaml
```

## セキュリティのベストプラクティス

1. **APIキーの管理**
   - APIキーをGitにコミットしない
   - `.gitignore`に`config.yaml`を追加済み（環境変数での設定を推奨）
   - 定期的にAPIキーをローテーション

2. **アクセス制御**
   - 必要最小限の権限のみ付与
   - 使用量の監視を設定

3. **バックアップ**
   - 設定ファイルの安全なバックアップ
   - 災害復旧計画の策定

## 料金について

- OpenAI APIは使用量（入出力トークン数）に応じて課金されます。解析結果の「使用トークン」で1枚あたりの消費量を確認できます
- 詳細は[OpenAI Pricing](https://openai.com/pricing)を確認
- `openai.image_detail` を `low` にすると画像のトークン消費を抑えられます（細かい文字の精度は下がります）

## サポート

設定で問題が発生した場合：
1. このガイドのトラブルシューティングを確認
2. `logs/drawing_analysis.log`でエラー詳細を確認
3. OpenAI Platform のステータスページを確認