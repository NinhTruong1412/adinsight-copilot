# Tiến độ AdInsight Copilot

**Cập nhật:** 2026-12-11 · **Phase hiện tại:** 2. Lát cắt mỏng: hỏi số liệu (chưa bắt đầu) ·
**Phase 0:** xong, 6/6 gate · **Phase 1:** xong, 4/4 gate

Quy ước cập nhật file này:

- Mỗi lần làm xong một việc: đánh dấu `[x]`, ghi một dòng vào [Nhật ký](#nhật-ký).
- Một gate chỉ được đánh dấu đạt khi có bằng chứng (lệnh đã chạy và kết quả). Chưa chạy thì để trống.
- Phase sau chỉ bắt đầu khi mọi gate của phase trước đã đạt.

## Tổng quan

| Phase | Trạng thái | Gate | Bắt đầu | Xong |
| --- | --- | --- | --- | --- |
| 0. Nền móng | **Xong** | 6/6 đạt | 2026-12-11 | 2026-12-11 |
| 1. Dữ liệu và warehouse | **Xong** | 4/4 đạt | 2026-12-11 | 2026-12-11 |
| 2. Lát cắt mỏng: hỏi số liệu | Chưa bắt đầu | 0/2 | | |
| 3. Nhánh kiến thức | Chưa bắt đầu | 0/3 | | |
| 4. Chẩn đoán và digest | Chưa bắt đầu | 0/1 | | |
| 5. Đánh giá và hoàn thiện | Chưa bắt đầu | 0/2 | | |
| 6. Cloud (tuỳ chọn) | Chưa bắt đầu | 0/1 | | |

## Phase 0. Nền móng

Mục tiêu: repo chạy được bằng vài lệnh `make`, chốt nguồn dữ liệu và nhà cung cấp LLM.

### Việc đã làm

- [x] Tạo repo git riêng `adinsight-copilot/` (nhánh `main`, chưa có commit)
- [x] `pyproject.toml` (Python 3.12, uv, hatchling), `uv.lock`, `.python-version`
- [x] `Makefile`: `setup`, `up`, `down`, `ps`, `logs`, `doctor`, `llm-pull`, `lint`, `fmt`, `test`,
      `test-int`, `ci`, `data-download`, `clean`
- [x] `docker-compose.yml`: Postgres 17 + pgvector (cổng 5433), Arize Phoenix ghim
      `version-22.3.0-nonroot` (cổng 6006, 4317, có healthcheck); script khởi tạo extension
      `vector` và `unaccent`
- [x] `.env.example` và `config.py` (pydantic-settings): toàn bộ biến môi trường của dự án
- [x] Lớp LLM: interface chung, client OpenAI-compatible (dùng cho cả API lẫn Ollama), client giả
      cho test, `complete_structured` (trả JSON đúng schema, tự sửa lại một lần khi sai)
- [x] Lớp embedding: `bge-m3` chạy local (chỉ tải model khi dùng lần đầu), hashing embedder cho test
- [x] Danh mục dataset (`configs/datasets.yaml`) và lệnh `adinsight data list|download`: giải nén
      an toàn (chặn zip-slip), ghi `MANIFEST.json` có SHA-256
- [x] Tải dataset công khai không cần tài khoản Kaggle (HTTPS ẩn danh); competition chỉ tải khi
      `BACKBONE_MODE=kaggle_ltv`
- [x] `adinsight doctor`: kiểm tra Python, `.env`, thư mục data, Postgres + extension, Phoenix,
      cấu hình LLM, Kaggle; `--ping-llm` gửi thử tới từng model và thử một request JSON theo schema
- [x] pre-commit: ruff, trailing whitespace, YAML/TOML, file lớn, private key
- [x] 57 unit test + 4 integration test; `README.md`, `DATA.md`
- [x] Repo cha `rag-cookbooks` bỏ qua thư mục này qua `.git/info/exclude` (không sửa file nào của
      repo cha)
- [x] Cài Ollama 0.40.21 (`brew install --cask ollama-app`), chọn `qwen3.5:9b` và `qwen3.5:4b`
- [x] `LLM_REASONING_EFFORT=none`: tắt thinking của Qwen 3.5 (đo trên 4B: JSON 0,7 s thay vì 21 s)
- [x] `make data-download`: tải `cookie_cats` và `play_store_reviews`, kiểm tra các trường, ghi
      giấy phép vào `DATA.md`

### Gate

| # | Điều kiện | Kết quả | Bằng chứng |
| --- | --- | --- | --- |
| 1 | Lint sạch | Đạt | `make lint`: `All checks passed!`, 25 file đã format |
| 2 | Unit test xanh | Đạt | `make test`: 57 passed |
| 3 | `make up` + `make test-int` xanh | Đạt | Cả 2 container `healthy`; `make test-int`: 4 passed; `make doctor`: 0 fail, 0 warn, 7 ok |
| 4 | `DATA.md` ghi nguồn dữ liệu | Đạt | 3 dataset, mục đích, phần nào là mô phỏng |
| 5 | `DATA.md` ghi giấy phép, chốt `BACKBONE_MODE` | Đạt | `synthetic`; giấy phép 2 dataset dùng tới đã ghi, competition không dùng |
| 6 | LLM trả lời được (`adinsight doctor --ping-llm`) | Đạt | 0 fail, 0 warn, 10 ok: `qwen3.5:9b` trả lời `OK`, `qwen3.5:4b` trả lời `OK`, JSON đúng schema trong 0,5 s |

### Việc của bạn

Không còn việc nào bắt buộc. Kaggle token chỉ cần nếu sau này muốn thử `BACKBONE_MODE=kaggle_ltv`
(xem `DATA.md`).

## Phase 1. Dữ liệu và warehouse

Mục tiêu: dựng lại toàn bộ dữ liệu nguồn (mô phỏng) và warehouse bằng hai lệnh, có semantic layer
và 40 bất thường có nhãn làm đáp án cho phần chẩn đoán.

### Việc đã làm

- [x] `configs/simulation.yaml`: 3 app, 13 quốc gia (3 tier), 4 format, 5 ad source, 5 kênh UA;
      warm-up 180 ngày trước cửa sổ để app đã có user cũ (DAU ~6.000, gần như phẳng)
- [x] `configs/anomalies.yaml`: 40 bất thường (34 kinh doanh + 6 đối chứng: mùa vụ, dữ liệu
      trễ), 12 dev / 28 test, 4 cặp chồng nhau có chủ đích
- [x] Generator `adinsight sim run` (numpy, tất định theo seed, doanh thu tính bằng micro-USD
      nguyên): install → retention → session → version → ad request → match → ad source →
      impression → giá từng impression. Ghi ra `data/raw/sim/`:
      Firebase (schema GA4 export, `event_params` lồng nhau, một bảng mỗi app × ngày), AdMob
      Network + Mediation (3 snapshot D+1..D+3), MMP + Google Ads, release, change log (gồm 24
      thay đổi vô hại làm nhiễu), crash, review (văn bản thật từ dataset Play Store), experiment
      (EXP-007 lấy số thật từ Cookie Cats), bảng tham chiếu, `MANIFEST.json` có SHA-256
- [x] `adinsight sim check`: manifest, AdMob khớp Firebase (lệch 0,02%), install MMP = `first_open`,
      độ tươi theo ngày as-of mô phỏng
- [x] dbt-duckdb: 18 staging, 4 intermediate, 16 marts (38 model), 115 test.
      `stg_admob__*` incremental `delete+insert`, luôn giữ snapshot mới nhất; test freshness tự viết
      (so với as-of, không so với giờ máy); `adinsight warehouse build` build vào
      `data/_build/` và chỉ thay `data/warehouse.duckdb` khi mọi test qua
- [x] Semantic layer MetricFlow: 11 semantic model, 33 metric công khai + 14 metric thành phần;
      `semantic/glossary.yaml` (tên tiếng Việt, synonym, giá trị); `adinsight warehouse catalog`
      ghi `data/catalog/catalog.json` và `metric_definitions.jsonl` (`doc_type = metric_definition`)
- [x] `adinsight warehouse anomalies` (z-score) và `adinsight warehouse parity` (MetricFlow so với
      SQL viết tay)
- [x] `Makefile`: `sim`, `data`, `dbt`, `anomalies`, `parity`, `gate1`, `test-wh`
- [x] Test: 69 unit (thêm 12), 3 warehouse end-to-end (sim nhỏ + dbt build thật + catalog +
      parity), đều chạy trong `make ci`

### Gate

| # | Điều kiện | Kết quả | Bằng chứng |
| --- | --- | --- | --- |
| 1 | Dựng lại từ thư mục trống bằng `make data && make dbt` | Đạt | `DATA_DIR=<thư mục trống> make gate1` (= `data` + `dbt` + `anomalies` + `parity`): exit 0, 97 s kể cả tải dataset. `MANIFEST.json` giống hệt từng byte bản trong `data/` (SHA-256 `c0bfb5f7d912…`) |
| 2 | Test dbt xanh | Đạt | `dbt build`: PASS=153, WARN=0, ERROR=0 (38 model + 115 test, gồm freshness, tái lập doanh thu, install = `first_open` theo app × ngày × quốc gia, snapshot mới nhất, đối soát AdMob/Firebase) |
| 3 | Bất thường kinh doanh có \|z\| ≥ 3 | Đạt | `make anomalies`: 34/34, 54/54 metric; \|z\| nhỏ nhất 3,63 (seed 42). Thử thêm seed 7 và 2026: cũng 34/34 (nhỏ nhất 3,35 và 3,89) |
| 4 | 10 metric khớp SQL viết tay | Đạt | `make parity`: 10/10 (ad_revenue, ecpm, match_rate, show_rate, imps_per_dau, arpdau, cpi, retention_d1, roas_d7, profit; mỗi metric một kiểu group-by / filter khác nhau) |

Gate 3 ghi "35 bất thường kinh doanh" trong spec, nhưng bảng phân bổ cho 34 (40 − 6 đối chứng).
Gate đo trên đủ 34.

### Ghi chú

- Số liệu mô phỏng (seed 42, 2026-05-01 → 2026-08-28): 130.575 install, DAU ~6.000, ARPDAU
  $0,034, retention D1/D7/D30 35% / 11% / 4,2%, ROAS paid D7 0,30 và D30 0,48. 120 ngày: doanh
  thu quảng cáo $24,3k, IAP $4,0k, chi phí UA $25,1k (app QR lỗ UA, app Cats có lãi).
  Toàn bộ là số mô phỏng, không phải số thật của công ty nào.
- Kích thước: `data/raw/sim` 195 MB, `warehouse.duckdb` 336 MB; sinh dữ liệu 24 s (RAM đỉnh
  ~2–3 GB), dbt build 9 s.
- Chưa làm được: chạy `stg_firebase__events` trên dataset Flood-It! (ADI-04) vì cần BigQuery;
  để Phase 6. Model đã viết theo đúng schema GA4 export.
- DuckDB 2.0 khác bản cũ: `.arrow()` trả về reader (dùng `.to_arrow_table()`), lambda viết
  `lambda x: ...` thay cho `x -> ...`, relation không còn `fetchone()`.
- MetricFlow: lọc theo entity phải dùng `{{ Entity('app') }}`; dimension riêng của fact có tiền tố
  primary entity (`admob_network_row__app_version`). Phase 2 lấy tên từ `catalog.json`.

## Phase 2. Lát cắt mỏng: hỏi số liệu

- [ ] FastAPI + LangGraph tối thiểu: understand, route, nhánh số liệu, verify số, respond
- [ ] Gọi MetricFlow bằng Python API thay vì CLI: mỗi lần `mf query` mất ~2,8 s, phần lớn là nạp
      manifest (đo trong `make parity`)
- [ ] `MetricQuery`, compile qua MetricFlow, sqlglot guard; UI Streamlit đơn giản
- [ ] 45 câu SQL bộ dev
- [ ] Tăng context của Ollama (mặc định trên máy này là 4096 token, không đủ cho prompt RAG):
      đặt `OLLAMA_CONTEXT_LENGTH` hoặc chỉnh trong Settings của app, rồi đo lại RAM với cả 2 model
- [ ] Quyết định node nào cần bật thinking (`reasoning_effort` theo từng lời gọi thay vì một biến
      chung)
- [ ] Đo độ trễ end-to-end. Trên máy 16 GB, Ollama chỉ giữ một model trong RAM (9B: 7,8 GB, 4B:
      4,2 GB); mỗi lần đổi model mất 1,5–3 s. Nếu router (4B) và sinh query (9B) xen kẽ nhau trong
      mỗi câu hỏi, cân nhắc dùng một model cho cả hai

Gate: execution accuracy ≥ 85% trên bộ dev · 0 số sai.

## Phase 3. Nhánh kiến thức

- [ ] Sinh corpus, indexer, schema Postgres `vector(1024)`
- [ ] Hybrid search + RRF + rerank, CRAG, mở rộng parent doc, trích dẫn; router đủ 5 loại

Gate: recall@5 ≥ 0,9 · faithfulness ≥ 0,9 · router ≥ 95% (đều trên bộ dev).

## Phase 4. Chẩn đoán và digest

- [ ] Các tool chẩn đoán, `decompose` (mix/rate) có unit test, agent ReWOO
- [ ] Gom cụm review, digest `--as-of`, DAG Airflow cho pipeline hằng ngày

Gate: nguyên nhân đúng nằm trong top-3 cho ≥ 80% bất thường dev.

## Phase 5. Đánh giá và hoàn thiện

- [ ] Eval trên bộ test, 6 ablation, báo cáo eval
- [ ] README đầy đủ, video demo; Slack Socket Mode nếu còn thời gian

Gate: báo cáo eval chỉ ghi số đo thật · người khác clone về chạy được bằng `make all`. Số liệu ghi
vào CV chỉ lấy từ báo cáo này.

## Phase 6. Cloud (tuỳ chọn)

- [ ] Target `bigquery` cho dbt, deploy lên Cloud Run

Gate: pipeline chạy được trên GCP.

## Quyết định

| Ngày | Quyết định | Lý do |
| --- | --- | --- |
| 2026-12-11 | Chạy local hoàn toàn; GCP để Phase 6 tuỳ chọn | Không tốn chi phí cloud; người review chạy được bằng `make` |
| 2026-12-11 | Python 3.12 (máy có 3.14, uv tự tải 3.12) | Thư viện ML và dbt hỗ trợ 3.12 ổn định hơn |
| 2026-12-11 | Postgres ở cổng 5433 | Tránh đụng Postgres có sẵn trên máy |
| 2026-12-11 | Phoenix thay Langfuse | Một container, nhẹ hơn Langfuse self-host |
| 2026-12-11 | Một client OpenAI-compatible cho mọi LLM | Đổi provider chỉ cần sửa `.env`; nếu provider chọn không có endpoint tương thích thì thêm client ở Phase 2 |
| 2026-12-11 | `bge-m3`, 1024 chiều | Đa ngôn ngữ (có tiếng Việt), chạy local |
| 2026-12-11 | Chốt `BACKBONE_MODE=synthetic` | Điều khoản competition cần đăng nhập mới đọc được; dự án phải chạy và công khai được với bất kỳ ai clone về |
| 2026-12-11 | Dataset công khai tải ẩn danh qua HTTPS | Người review không cần tài khoản Kaggle |
| 2026-12-11 | Phoenix `version-22.3.0-nonroot` | Ghim phiên bản; image nonroot chạy bằng uid 65532 |
| 2026-12-11 | LLM local: Ollama, `qwen3.5:9b` (LARGE) và `qwen3.5:4b` (SMALL) | Bạn chọn Ollama; Qwen mạnh về tool calling, JSON và tiếng Việt; tổng ~10 GB, vừa RAM 16 GB |
| 2026-12-11 | Mặc định tắt thinking (`LLM_REASONING_EFFORT=none`) | Thinking làm chậm 20–30 lần; router và grader không cần. Bật lại theo từng node ở Phase 2–4 nếu eval cho thấy có lợi |
| 2026-12-11 | Warehouse local: DuckDB + dbt-duckdb + MetricFlow thay BigQuery | Chạy offline, không tốn phí; target BigQuery để Phase 6 |
| 2026-12-11 | Warm-up 180 ngày, retention có đuôi `exp(-d/120)` | Không có warm-up thì app bắt đầu từ 0 user, DAU tăng 3–5 lần trong cửa sổ; nay DAU gần như phẳng (+13%, chủ yếu do install tăng) |
| 2026-12-11 | Chỉnh kinh tế: eCPM ×1,6, CPI ×0,45 | Lần chạy đầu ROAS D30 chỉ 0,12–0,18; nay 0,40–0,62 theo kênh, mức thường gặp của game casual |
| 2026-12-11 | Freshness so với ngày as-of mô phỏng (test dbt tự viết), không dùng `dbt source freshness` | Dữ liệu mô phỏng nằm ở quá khứ; so với giờ máy thì luôn lỗi |
| 2026-12-11 | Build vào `data/_build/warehouse.duckdb` rồi thay file | DuckDB đặt tên database theo tên file và dbt ghi tên đó vào semantic manifest; khác tên thì MetricFlow không tìm thấy bảng |
| 2026-12-11 | `glossary.yaml` quyết định metric nào copilot được dùng | Metric thành phần (phần tử của tỷ lệ) không lộ ra; export báo lỗi nếu metric công khai thiếu synonym |
| 2026-12-11 | Baseline z-score bỏ cả "đuôi" của bất thường khác (SDK hỏng 10 ngày, traffic T3 14 ngày) | User chậm cập nhật bản vá, user T3 mua thêm vẫn còn hoạt động sau khi sự cố kết thúc |

## Nhật ký

- **2026-12-11 (4)** Phase 1 xong, 4/4 gate. Generator, dbt (38 model, 115 test), MetricFlow
  (33 metric), glossary và catalog. Lần chạy đầu chỉ 25/34 bất thường đạt z ≥ 3: baseline lẫn
  đuôi của sự cố SDK; ANO-021 đặt trên campaign `ww` có CPI dao động theo cơ cấu tier (chuyển
  sang `qr_meta_t1`); traffic shift quá nhỏ (tăng lên 500–800 install/ngày). Seed 2026 có một ca
  2,96 → tăng hiệu ứng eCPM của floor từ ×1,15 lên ×1,22; nay 3 seed đều 34/34. Sửa thêm: SDK bị
  hạ cấp sau hotfix, app bắt đầu từ 0 user (thêm warm-up), ROAS quá thấp, tên database trong
  semantic manifest. `make ci`: lint sạch, 69 unit + 4 integration + 3 warehouse passed.

- **2026-12-11 (3)** Phase 0 xong. Tải `qwen3.5:9b` và `qwen3.5:4b`; thêm `LLM_REASONING_EFFORT`
  (tắt thinking). `make ci`: lint sạch, 57 unit + 4 integration passed; pre-commit: tất cả Passed;
  `doctor --ping-llm`: 10/10 ok. Đo được: 9B khi đã nạp 0,3 s, 4B 0,2 s; hai model không cùng nằm
  trong RAM.

- **2026-12-11 (2)** Docker chạy lại. Image Phoenix `latest` hỏng từ lần tải lúc đầy ổ đĩa (839 file
  `.py` đều 0 byte); Docker dùng lại snapshot hỏng kể cả khi pull lại, nên chuyển sang biến thể
  `-nonroot` (lớp nền khác, giải nén mới) và ghim phiên bản. `make ci` xanh. Tải ẩn danh 2 dataset,
  ghi giấy phép, chốt backbone `synthetic`. Cài Ollama, chọn model Qwen 3.5.

- **2026-12-11** Tạo repo và dựng Phase 0. Lint và 44 unit test đều qua. `make up` hỏng vì ổ đĩa
  còn 282 MB; Docker báo lỗi I/O trong kho image. Integration test, doctor và `--ping-llm` chưa
  chạy được.
