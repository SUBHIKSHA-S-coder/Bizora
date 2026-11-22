# Demonstration script: BIZORA in about 5 minutes

This is one complete business cycle: **20 cartons of Potato Chips, from the salesman's order to the auditor's review.**
`demo/order_to_audit_demo.mp4` shows the same steps with captions. It was recorded before the BIZORA rebranding and the AI Assistant, so it doesn't show them. Use it to rehearse, or keep it as a backup if the live demo fails.

## Before you record (5 minutes)
1. `python reset_database.py`: restores the original data. Your current file is saved in `backups/` first.
2. `python app.py`, then open http://127.0.0.1:5000.
3. **Saves time:** open a separate browser window for each role and sign in once in each. Each window keeps its own sign-in. In Chrome, use one normal window, one incognito window and a second Chrome profile. You can also sign out and in again; every step below names the account to use. The password is `Demo@2026` for all accounts.
4. Zoom the browser to 110–125% so the text is readable in the recording.
5. Recording on Windows: **Win + Alt + R** starts and stops the Xbox Game Bar recorder. OBS Studio also works. Speak the "Say" lines below.

## The run sheet
| Time | Sign in as | Click | Say |
|---|---|---|---|
| 0:00 | – | Login page | "This is an Order-to-Audit system for a small snack factory. Each of six roles sees only its own work, and the server enforces this, not just the menu." |
| 0:15 | `sm.arun` | **Sales Orders → New order**. Customer: *Bharath Super Market, Coimbatore*. Enter **20** cartons in the Potato Chips 100 g row. **Create order** | "The salesman books 20 cartons, which is 600 packets at ₹25. He can only choose customers in his own territory. The order waits for verification." |
| 0:40 | `admin` | Open the order. Point to **Credit check** and **Stock check**. **Verify order** | "The admin sees the customer's credit and the stock before approving. There are only 179 packets in stock, so the shortfall goes to the production plan." |
| 1:00 | `prod.mgr` | **Production**. Potato Chips row: 2 batches. **Plan**. Open the first batch | "The plan compares open orders with stock. For each batch the system calculates the BOM: 120 kg potato, 12 litres of oil, spice, pouches and cartons, with the stock on hand." |
| 1:25 | `stores` | First batch: change *Refined Sunflower Oil* to **12.6**. **Issue materials**. Issue the second batch unchanged | "The store keeper issues what was actually used. The extra 0.6 litres of oil is highlighted, and the auditor will see it later." |
| 1:45 | `prod.mgr` | First batch: **290** good packets, reason *Sealing rejects*. **Complete batch**. Second batch: 300. **Complete** | "Production records the real output: 10 packets wasted, 96.67% yield. Cost per packet comes from the materials actually issued." |
| 2:05 | `stores` | **Inventory** → finished goods | "Finished stock went up by 590. Every balance comes from the stock ledger." |
| 2:15 | `accounts` | **GST Billing & Dispatch**. In the order's row enter vehicle *TN 37 CK 4521*. **Invoice & dispatch**. Then **Download PDF** | "Only verified orders with enough stock can be invoiced. It's an intra-state sale, so CGST is ₹375 and SGST is ₹375, a total of ₹15,750. The dispatch is recorded with the invoice." |
| 2:45 | `accounts` | **Payments**. Search the invoice. ₹10,000, UPI, UTR. **Save**. Then pay the balance in cash | "A part payment makes the invoice Partially Paid, and the balance is paid in cash. A receipt can never exceed the balance, and UPI needs a reference." |
| 3:05 | `auditor` | **Audit** (month 2026-10) | "This is the audit page for October. Material used above the BOM is ₹20,481. Yield is 95.87%. Output GST is ₹1,01,329 against ₹75,128 of input GST. Outstanding is ₹23,74,427, of which ₹7,23,097 is overdue. These match the reference figures in the README." |
| 3:30 | `auditor` | **Reports → Batches with the largest material excess** (this month) → **Transaction Trail** | "Today's batch is in the variance report with its 0.6 litres of extra oil. The trail shows who did each step and when. The auditor can see everything and change nothing." |
| 3:50 | `stores` → `accounts` | Inventory → **Physical stock count**: potato **50**, reason chosen, **Save**. Then **Audit → Approve & post** | "A stock count finds a shortage. It changes stock only after Accounts approve it, and never by the person who counted." |
| 4:10 | `accounts` | **AI Assistant**: ask *What are today's sales?*, then *What is my pending payment?*, then *delete invoice INV/26-27/00001* | "BIZORA's assistant answers from our own database. Today's sale of ₹15,000 is already there. It recommends who to follow up for payment. It is read-only, so it refuses to delete anything." |
| 4:35 | `sm.arun` | **AI Assistant**: ask *Which product gives maximum profit?*, then *What is my pending payment?* | "The assistant follows the same permissions as the screens. A salesman can't see profit, and he sees only his own territory's dues." |
| 4:50 | `prod.mgr` | **AI Assistant**: *What will we sell in the next 4 weeks?*, then *and for potato chips*, then *potato eppo theerum* | "Predictions are shown separately from facts. The forecast was tested on the last 4 known weeks before being shown: 62% accurate overall, and the range is wide because 13 weeks can't capture festival peaks. The follow-up keeps the topic. Tanglish works too: potato is already short for the order backlog, so it recommends ordering today." |
| 5:20 | `prod.mgr` | **Forecasts** screen | "Each model's test result for each product. The best one is used, and it is never worse than simply repeating last week." |
| 5:40 | `auditor` | **Audit → Audit pack (Excel)** and **Assistant Log** | "Every report exports to Excel and PDF, and every question asked to the assistant is logged. That is BIZORA, from order to audit, in one cycle." |

## If something goes wrong during the demo
- **"Not enough finished stock" when invoicing:** a batch was not completed yet. Finish step 1:45.
- **"Not enough Potato" when issuing:** the 3:50 stock count was approved before production. Reset the database, or raise a purchase order for potato and post the GRN first.
- **Want to run it again:** stop the app, run `python reset_database.py`, then start the app again.
