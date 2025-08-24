# Python Code Execution API (Pylearn.net)

Bu repo, `code.pylearn.net` alan adında çalışacak güvenli bir Python kod çalıştırma API’sini içerir. API, gelen Python kodunu izole Docker konteynerlerinde, sıkı güvenlik ve kaynak limitleri ile çalıştırır ve sonuçları döner. Sadece `https://pylearn.net` kökeninden gelen isteklere izin verilir.

## Hızlı Başlangıç

```bash
# Proje klasörü
cd code/python-execution-api

# Sanal ortam (opsiyonel)
python -m venv venv
# Windows
venv\Scripts\activate
# Unix
# source venv/bin/activate

pip install -r requirements.txt

# Geliştirme
set API_KEY=your-secret-api-key && set PORT=8000 && uvicorn main:app --reload
# Unix karşılığı:
# API_KEY=your-secret-api-key PORT=8000 uvicorn main:app --reload
```

Sağlık kontrolü:

```bash
curl http://localhost:8000/health
```

Kod çalıştırma:

```bash
curl -X POST "http://localhost:8000/execute" \
  -H "X-API-Key: your-secret-api-key" \
  -H "Origin: https://pylearn.net" \
  -H "Content-Type: application/json" \
  -d '{"code":"print(\"Hello, World!\")"}'
```

## Güvenlik

- CORS: sadece `https://pylearn.net`
- API anahtarı: `X-API-Key` header
- Docker izolasyonu: `network_mode=none`, `cap_drop=ALL`, read-only FS, non-root kullanıcı, `pids_limit`, `cpu_quota`, `mem_limit`, `no-new-privileges`, `/tmp` için tmpfs

## Yapılandırma

`env.example`'ı çoğaltıp düzenleyin:

```
API_KEY=your-secret-api-key
PORT=8000
```

## Docker ile Çalıştırma

```bash
# Build
docker build -t pylearn-code-api .

# Run (Docker sock mount ile)
docker run --rm -p 8000:8000 \
  -e API_KEY=your-secret-api-key \
  -e PORT=8000 \
  -v /var/run/docker.sock:/var/run/docker.sock \
  --name pylearn-code-api pylearn-code-api
```

## Coolify ile Dağıtım

- Kaynak: Git repo (bu dizin)
- Dockerfile: `./Dockerfile`
- Container Port: `8000`
- Environment:
  - `API_KEY=your-secret-api-key`
  - `PORT=8000`
- Domain: `code.pylearn.net` (HTTPS etkin)
- Volumes:
  - `/var/run/docker.sock:/var/run/docker.sock`
- Kaynak limitleri: en az 1 GB RAM / 1 CPU

DNS: `A` kaydı `code.pylearn.net` -> Coolify sunucu IP

## API Referansı

- `POST /execute`
- `GET /health`

İstek/yanıt şemaları, entegrasyon ve bileşen örnekleri kullanıcı dokümantasyonunda verildiği şekildedir.

## Next.js Entegrasyonu

`utils/codeExecution.ts` ve `components/CodeEditor.tsx` örneklerini projeye ekleyerek doğrudan kullanabilirsiniz. `NEXT_PUBLIC_CODE_EXECUTION_API_KEY` değerini `.env`'de ayarlamayı unutmayın ve isteklerde `Origin: https://pylearn.net` başlığını geçin.

## Sorun Giderme

- Docker bağlantı hatası: Docker servis durumu, kullanıcı grup yetkisi, `/var/run/docker.sock` izinleri
- İzin sorunları: kullanıcıyı `docker` grubuna ekleyip oturumu yenileyin
- Konteyner temizliği: `docker rm -f $(docker ps -aq --filter name=code_exec_)`
- Bellek/CPU: limitleri arttırın, `docker stats` ile izleyin
