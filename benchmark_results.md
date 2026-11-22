# NIT section 5 benchmark - results

Run on a fresh database seeded by `seed_benchmark.py`. Steps (by role):

- 1. [supervisor] Purchase PO-0001: 60 kg flour @ ₹45 received (GRN against supplier invoice FS/0001)
- 2. [supervisor] Run PB-00001: issued 40 kg flour, 10.5 L oil, 1.2 kg spice mix
- 3. [supervisor] Output 188 good packets, 6 pouches damaged, 9 cartons used
- 4. [salesman.a] Order SO-00001: Retailer A (Tamil Nadu), 150 packets
- 5. [admin] Approved SO-00001, invoice INV/26-27/00001 (CGST+SGST), dispatched
- 6. [salesman.b + admin] Order SO-00002: Distributor B (Karnataka) 120 packets - shortage 32 flagged, invoice refused: True
- 7. [admin] Payment ₹4,000 from Retailer A against INV/26-27/00001
- 8. [supervisor] Labour ₹1,200 and gas/power ₹600 added to the run
- 9. [auditor] 26 report files + audit pack + invoice PDF for 2026-11 written to benchmark_output/

| Check | Expected | BIZORA | Result |
|---|---|---|---|
| Flour closing balance | 120 kg | 120 kg | PASS |
| Oil closing balance | 19.5 L | 19.5 L | PASS |
| Pouches closing balance | 306 | 306 | PASS |
| Finished goods after run | 238 packets | 238 packets | PASS |
| Finished goods after Retailer A dispatch | 88 packets | 88 packets | PASS |
| Yield variance | −6%, flagged | -6%, flagged | PASS |
| Oil consumption variance | +5%, flagged | +5%, flagged | PASS |
| Retailer A invoice | ₹7,500 + ₹187.50 + ₹187.50 = ₹7,875 | ₹7,500.00 + ₹187.50 CGST + ₹187.50 SGST = ₹7,875 | PASS |
| Retailer A outstanding | ₹3,875 | ₹3,875 | PASS |
| Distributor B order | Shortage of 32 packets flagged; IGST applies | shortage 32 flagged; IGST (inter-state) ₹300.00; invoice refused | PASS |
| Cost per packet | your figure, method stated | ₹31.14 (₹5,855.00 ÷ 188); moving weighted average; labour+gas charged to the run | PASS |

## Cost per packet - how it is calculated

| Item | Quantity | Rate (₹) | Amount (₹) |
|---|---|---|---|
| Flour | 40 | 43.125 | 1,725.00 |
| Cooking oil | 10.5 | 140 | 1,470.00 |
| Salt and spice mix | 1.2 | 200 | 240.00 |
| 200 g pouch | 194 | 2.5 | 485.00 |
| Carton (holds 20 packets) | 9 | 15 | 135.00 |
| Labour (run overhead) | | | 1,200.00 |
| Power/Gas (run overhead) | | | 600.00 |
| **Total** | | | **5,855.00** |

Cost per packet = ₹5,855.00 ÷ 188 good packets = **₹31.14**; margin at ₹50 = ₹18.86 (37.72%).

Flour is valued at the moving weighted average after the purchase: (100 kg × ₹42 + 60 kg × ₹45) ÷ 160 kg = ₹43.125/kg, so 40 kg = ₹1,725.00. (With FIFO the 40 kg would come from the ₹42 opening stock: ₹1,680, and the cost per packet would be ₹30.90.)
Pouches used = 188 packed + 6 damaged = 194. Cartons used = 9 (180 packets; 8 packets loose).

**Overall: ALL CHECKS PASS**
