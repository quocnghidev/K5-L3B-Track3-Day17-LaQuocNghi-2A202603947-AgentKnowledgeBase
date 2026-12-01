# Báo cáo Lab Day 17 — Agent Knowledge Base

**Họ tên:** Lã Quốc Nghị · **MSSV:** 2A202603947 · **Provider / model:** `LLM_PROVIDER=codex-cli`, `MODEL_STRONG=gpt-6.1-sol`, `MODEL_FAST=gpt-6.1-sol`

## 0. Đọc repo (mục 0.1)

1. Benchmark công bằng vì mọi hệ thống gọi cùng `kb.llm.chat()` (cùng client/model/`max_tokens`); chỉ khác *context*. Token của worker song song được `_merge` vào `Usage` của thread cha trong `llm.imap`/`pmap`.
2. Metadata trang: `url`, `title`, `section`, `prev/next`, `links`, `symbols`, `markdown`. `prev/next` + `links` → deterministic graph (`NEXT`/`LINKS_TO`) và tool `follow_links`; `symbols` → cạnh `MENTIONS`/`MEMBER_OF`.
3. Loại câu: single_hop (13), multi_hop (4), cross_component (3), aggregation (2), conflict (1), unanswerable (2). Dự đoán flat thua ở **conflict / multi_hop / cross_component** (thông tin rải nhiều trang hoặc mâu thuẫn).

## 1. Khám phá corpus

| Section | Số trang |
|---|---|
| timeline-js | 24 |
| timeline-react | 21 |
| examples | 13 |
| features | 12 |
| installing | 10 |
| basics | 8 |
| best-practices | 7 |
| integrations | 6 |
| about | 5 |
| graph-nexus | 3 |
| site | 1 |

Trang dài nhất / ngắn nhất: `graph-nexus-timeline-js-api` (41246) / `examples-teammessages` (105) · Gần trùng: **16** cặp (chủ yếu timeline-react ≈ timeline-js) · Top symbol: `Chart.load` (12), `Chart.layout` (10), `Chart.foreground` (8).

Nhận xét: corpus có **nhân bản lớn** giữa Timeline JS/React và API symbols lặp trên nhiều trang; câu conflict/multi-hop cần ghép nhiều nguồn → chunk BM25 dễ lấy đúng từ khóa nhưng thiếu “đủ ngữ cảnh”.

## 2. Chunking, BM25, flat RAG

Trên 23 câu có gold, cả `fixed` và `heading` đều đưa ≥1 gold page vào top-6 (23/23). Breadcrumb vẫn hữu ích vì chunk mang `Title > H2 > H3` nên BM25 khớp được heading/feature name khi body ngắn; tokenizer tách `camelCase`/`dotted.names` (`webGLSupport` → `web gl support`) giúp khớp câu hỏi API.

| Câu hỏi | Gold page | `fixed` top-6 | `heading` top-6 |
|---|---|---|---|
| q01 | webgl | có | có |
| q05 | self-links | có | có |
| q08 | map-mode | có | có |
| q10 | 3d-view + map-mode | có | có |
| q11 | pdf-export + security + third-party | có | có |

## 3. Agentic loop

| Câu | Số bước | Chuỗi hành động | Dừng vì |
|---|---|---|---|
| q01 | 1 | `answer` | đủ ngay sau search ban đầu |
| q25 | 4 | `search` → `follow_links(graph-nexus)` → `open_page` → `search` | hết bước / vẫn thiếu (unanswerable) |
| q24 | 3 | 3× `search` (pricing) | kẹt (search không thêm bằng chứng mới) rồi abstain |

Agentic trung bình **2.3 LLM calls/câu** vs flat **1.0**; tokens in ~2540 vs ~1137. Chi phí/câu gần nhau (≈0.0027 vs 0.0028 USD theo PRICE placeholder) vì judge dùng tier fast rẻ hơn.

## 4. Compiled wiki

- CONFLICT PDF (đã đối chiếu trang gốc): *PDF export requires no extra dependency … [graph-nexus-features-pdf-export] vs … PDFKit … [graph-nexus-about-security] … [graph-nexus-integrations-third-party-libraries]*. Trang gốc xác nhận: pdf-export ghi “None. The PDF writer is built into Nexus”; security/third-party ghi cần PDFKit.
- Chi phí index wiki: **132** calls, **241254 / 69303** token, **0.5659** USD (placeholder).

## 5. Knowledge graph

| Loại / quan hệ | Số lượng | Lớp |
|---|---|---|
| nodes tổng | 981 | — |
| edges tổng | 3319 | det 1401 / llm 635 / derived 1283 |
| Page / Symbol / Feature… | 110 / 266 / 117… | det + llm |
| MENTIONS / MENTIONED_IN / RELATED | 434 / 893 / 390 | det / derived / derived |
| REQUIRES / INCOMPATIBLE_WITH | 101 / 29 | llm |

- Giữ **635** triple hợp lệ từ 110 trang (~5.8/trang; 10 trang 0 triple). Không log tỷ lệ reject thô; bộ lọc loại quan hệ ngoài ontology + `evidence_ok`.
- Triple hữu ích: `view3d -INCOMPATIBLE_WITH-> map mode`; `PDF chart export -REQUIRES-> PDFKit`; `map mode -INCOMPATIBLE_WITH-> open combos`.
- Triple sai lọt lưới: `Nexus -REQUIRES-> browser` (evidence có trong trang nhưng quan hệ quá rộng / ít giá trị retrieval).

## 6. GraphRAG

- q11: subgraph pages gồm `pdf-export`, `security`, `chart-export`, …; flat top-6 cũng có cả `third-party-libraries` + `security` + `pdf-export`. Graph textualize ưu tiên fact LLM nhưng generator vẫn chọn một phía (score 0.5) giống flat/agentic; **wiki** mới đạt 1.0 nhờ mục CONFLICT đã biên dịch sẵn.
- Bỏ hub cut-off: nodes/edges 216/445 → **304/713** (nhiều nhiễu hub như trang site/object lớn).

## 7. Benchmark

| system | accuracy | gold-page recall | latency (s) | LLM calls | tokens in / out | cost / q (USD) | errors |
|---|---|---|---|---|---|---|---|
| closed_book | 26% | 0% | 34.10 | 1.0 | 67 / 46 | 0.0006 | 0 |
| flat | 92% | 93% | 12.60 | 1.0 | 1137 / 57 | 0.0028 | 0 |
| agentic | 94% | 92% | 29.85 | 2.3 | 2540 / 93 | 0.0027 | 0 |
| wiki | 74% | 98% | 12.73 | 1.0 | 2731 / 57 | 0.0060 | 0 |
| graph | 70% | 72% | 11.85 | 1.0 | 2271 / 48 | 0.0050 | 0 |
| hybrid | 82% | 98% | 13.76 | 1.0 | 2497 / 52 | 0.0055 | 0 |

1. **agentic** thắng tổng (94%) và aggregation (q07 đủ betweenness+PageRank+eigencentrality). **flat** rất mạnh single/cross (q10). **wiki** thắng conflict q11. **graph** kém single_hop hơn flat (q03/q20 mất organic/default).
2. Recall cao không đảm bảo đúng: flat q11 recall 1.0 nhưng score 0.5 (không nêu mâu thuẫn); wiki q03 recall 1.0 nhưng abstain sai.
3. Hòa vốn wiki/graph/**hybrid**: cost/q **cao hơn** flat → **không bao giờ** hòa vốn bằng tiết kiệm token lúc hỏi (index wiki 0.57$, graph 0.64$). Giá trị của chúng nằm ở câu conflict/biên soạn, không ở $/câu.
4. Kiểm tra tay 5 câu (q03/q07/q10/q11/q24): đồng ý judge **5/5**. Thiên lệch có thể: judge cùng model với generator; ưu tiên câu dài/đủ buzzword (Zheng 2023; Panickssery 2024).
5. Bootstrap 95% (1000 resamples): agentic−flat CI [0.00, 0.06] chứa 0 (chưa đủ bằng chứng hơn rõ); flat−graph [0.08, 0.38] **không** chứa 0.

Giới hạn: n=25, một lần chạy, giá token là placeholder, provider `codex-cli` (latency cao, token xấp xỉ).

## 8. Khuyến nghị

Với SDK docs nội bộ tương tự Graph Nexus (API rõ tên, trùng Timeline-style, thỉnh thoảng mâu thuẫn): **ưu tiên flat BM25 + agentic sufficient-context** làm mặc định — accuracy cao, không tốn index. Thêm **compiled wiki** khi cần phát hiện conflict/audit nhất quán (q11). Graph/hybrid chỉ đáng nếu có nhiều câu multi-hop cấu trúc quan hệ và sẵn sàng trả chi phí index + bảo trì ontology; trên benchmark này chúng chưa bù lại flat.
