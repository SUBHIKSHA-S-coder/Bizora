"""Synthetic dataset generator for the Order-to-Audit Management System
(small-scale snack manufacturer, Tamil Nadu). Period: 01-Aug-2026 to 31-Oct-2026.
Day-by-day simulation so stock, production, invoices and payments reconcile."""
import random, math, os, sqlite3
from datetime import date, timedelta
import pandas as pd

random.seed(42)
OUT = "/home/claude/out/order_to_audit_dataset"
os.makedirs(OUT + "/csv", exist_ok=True)
START, END = date(2026, 8, 1), date(2026, 10, 31)
STATE = "Tamil Nadu"

def r2(x): return round(x + 1e-9, 2)
def r3(x): return round(x + 1e-9, 3)

# ---------------- MASTER DATA ----------------
company = [dict(company_name="Sri Annapoorna Snacks & Sweets (Demo)", gstin="33AAAFS0000A1Z5",
                address="SIDCO Industrial Estate, Kurichi", city="Coimbatore", state=STATE,
                fssai_license="12426000000000", financial_year="2026-27", phone="0422-0000000")]

users = [
 ("U01","admin","Lakshmi R","Admin"),("U02","prod.mgr","Murugan K","Production Manager"),
 ("U03","stores","Selvi P","Store Keeper"),("U04","accounts","Ramesh V","Accountant"),
 ("U05","auditor","CA Priya S","Auditor (read-only)"),
 ("U06","sm.arun","Arun Kumar","Salesman"),("U07","sm.bala","Balaji M","Salesman"),
 ("U08","sm.karthik","Karthik S","Salesman"),("U09","sm.dinesh","Dinesh R","Salesman")]
users = [dict(user_id=a,username=b,full_name=c,role=d,is_active=1) for a,b,c,d in users]

salesmen = [
 dict(salesman_id="S01",user_id="U06",name="Arun Kumar",phone="98430 10001",territory="Coimbatore City",commission_pct=2.0),
 dict(salesman_id="S02",user_id="U07",name="Balaji M",phone="98430 10002",territory="Tiruppur & Erode",commission_pct=2.0),
 dict(salesman_id="S03",user_id="U08",name="Karthik S",phone="98430 10003",territory="Pollachi & Udumalpet",commission_pct=2.0),
 dict(salesman_id="S04",user_id="U09",name="Dinesh R",phone="98430 10004",territory="Kerala & Karnataka (inter-state)",commission_pct=2.5)]

towns = {"S01":["Coimbatore"]*5+["Gandhipuram","Peelamedu","Saravanampatti","Singanallur"],
         "S02":["Tiruppur","Tiruppur","Erode","Erode","Avinashi","Perundurai"],
         "S03":["Pollachi","Pollachi","Udumalpet","Kinathukadavu"],
         "S04":["Palakkad","Thrissur","Mysuru","Kollegal"]}
interstate = {"Palakkad":"Kerala","Thrissur":"Kerala","Mysuru":"Karnataka","Kollegal":"Karnataka"}
state_code = {"Tamil Nadu":"33","Kerala":"32","Karnataka":"29"}
shop_words = ["Sri Murugan","Annai","Balaji","Lakshmi","Ganesh","Velmurugan","Sakthi","Kumaran","Vinayaga",
              "Meenakshi","Ayyappa","Rajam","Senthil","Kaveri","Amman","Saravana","Malabar","Kerala",
              "Royal","New Star","Krishna","Bharath","Ponni","Thangam","Sree Gokulam","Mahalakshmi",
              "Nilgiris","Kongu","Vasantham","Janatha"]
shop_types = ["Stores","Super Market","Bakery","Departmental Store","Traders","Agencies","Provision Store","Distributors"]
L = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
def fake_gstin(st):
    return f"{state_code[st]}{''.join(random.choices(L,k=5))}{random.randint(1000,9999)}{random.choice(L)}1Z{random.choice(L+'0123456789')}"

customers=[]; cid=1
for s in salesmen:
    n = {"S01":14,"S02":10,"S03":8,"S04":8}[s["salesman_id"]]
    for _ in range(n):
        town = random.choice(towns[s["salesman_id"]]); st = interstate.get(town, STATE)
        typ = random.choice(shop_types)
        ctype = "Distributor" if typ in ("Distributors","Agencies","Traders") else ("Retailer" if random.random()<0.75 else "Retailer (Unregistered)")
        if s["salesman_id"]=="S04": ctype = "Distributor"
        gst = "" if ctype=="Retailer (Unregistered)" else fake_gstin(st)
        terms = 30 if ctype=="Distributor" else random.choice([0,7,15,15])
        customers.append(dict(customer_id=f"C{cid:03d}", customer_name=f"{random.choice(shop_words)} {typ}",
            customer_type=ctype, gstin=gst, phone=f"9{random.randint(100000000,999999999)}", city=town, state=st,
            state_code=state_code[st], salesman_id=s["salesman_id"], credit_days=terms,
            credit_limit= 150000 if ctype=="Distributor" else (0 if terms==0 else 25000),
            payment_behaviour=random.choices(["Prompt","Average","Slow","Defaulter"],[45,35,15,5])[0]))
        cid+=1
# make names unique
seen={}
for c in customers:
    k=c["customer_name"]
    if k in seen: seen[k]+=1; c["customer_name"]=f"{k} ({c['city']})"
    else: seen[k]=1

suppliers = [
 dict(supplier_id="V01",supplier_name="Kongu Flour Mills",gstin=fake_gstin(STATE),city="Coimbatore",state=STATE,supplies="Rice flour, Besan, Fried gram",credit_days=15),
 dict(supplier_id="V02",supplier_name="Sakthi Edible Oils",gstin=fake_gstin(STATE),city="Erode",state=STATE,supplies="Refined sunflower oil",credit_days=7),
 dict(supplier_id="V03",supplier_name="Aachi Spice Traders (Demo)",gstin=fake_gstin(STATE),city="Coimbatore",state=STATE,supplies="Salt & spice mix, Chilli powder",credit_days=15),
 dict(supplier_id="V04",supplier_name="Uzhavar Vegetable Mandi",gstin="",city="Mettupalayam",state=STATE,supplies="Potato, Raw banana",credit_days=0),
 dict(supplier_id="V05",supplier_name="Palani Sugar & Dairy Agencies",gstin=fake_gstin(STATE),city="Palani",state=STATE,supplies="Sugar, Ghee, Peanuts",credit_days=15),
 dict(supplier_id="V06",supplier_name="Flexi Pack Industries",gstin=fake_gstin(STATE),city="Tiruppur",state=STATE,supplies="Printed pouches, Sweet boxes",credit_days=30),
 dict(supplier_id="V07",supplier_name="Sri Venkateswara Corrugated Boxes",gstin=fake_gstin(STATE),city="Coimbatore",state=STATE,supplies="Master cartons",credit_days=30)]

# id, name, category, uom, rate, gst, hsn, supplier, reorder_level, reorder_qty, lead_days, opening
RM = [
 ("RM01","Rice Flour","Raw Material","kg",38,5,"1102","V01",400,1500,2,900),
 ("RM02","Besan (Gram Flour)","Raw Material","kg",85,5,"1106","V01",300,1000,2,650),
 ("RM03","Refined Sunflower Oil","Raw Material","litre",140,5,"1512","V02",300,1200,2,700),
 ("RM04","Salt & Spice Mix","Raw Material","kg",220,5,"0910","V03",25,100,3,60),
 ("RM05","Potato (raw)","Raw Material","kg",28,0,"0701","V04",400,1200,1,600),
 ("RM06","Raw Banana (Nendran)","Raw Material","kg",30,0,"0803","V04",300,1000,1,500),
 ("RM07","Sugar","Raw Material","kg",44,5,"1701","V05",200,800,3,450),
 ("RM08","Ghee","Raw Material","kg",620,5,"0405","V05",80,300,3,180),
 ("RM09","Peanuts","Raw Material","kg",120,5,"1202","V05",80,300,3,160),
 ("RM10","Chilli Powder","Raw Material","kg",260,5,"0904","V03",10,40,3,25),
 ("RM11","Printed Pouch 200 g","Packing Material","pcs",1.8,18,"3923","V06",4000,15000,5,9000),
 ("RM12","Printed Pouch 500 g","Packing Material","pcs",3.2,18,"3923","V06",1500,5000,5,3000),
 ("RM13","Printed Pouch 100 g","Packing Material","pcs",1.2,18,"3923","V06",2500,10000,5,6000),
 ("RM14","Sweet Box 250 g","Packing Material","pcs",6.5,18,"4819","V06",800,3000,5,1800),
 ("RM15","Master Carton (5-ply)","Packing Material","pcs",22,18,"4819","V07",300,1200,4,700),
 ("RM16","Fried Gram (Pottukadalai)","Raw Material","kg",110,5,"0713","V01",60,250,2,120)]
raw_materials = [dict(rm_id=a,rm_name=b,category=c,uom=d,std_rate=e,gst_rate=f,hsn_code=g,default_supplier_id=h,
                      reorder_level=i,reorder_qty=j,lead_time_days=k) for a,b,c,d,e,f,g,h,i,j,k,_ in RM]
rm = {x["rm_id"]:x for x in raw_materials}
rm_open = {a:l for a,*_,l in RM}

# id, name, category, net_wt_g, pack/carton, mrp, rate(ex-GST), gst, hsn, shelf_days, safety_stock, opening
PR = [
 ("P01","Murukku 200 g","Savoury",200,20,60,42,5,"2106",90,600,700),
 ("P02","Murukku 500 g","Savoury",500,10,140,98,5,"2106",90,250,260),
 ("P03","Mixture 200 g","Savoury",200,20,65,45,5,"2106",90,600,640),
 ("P04","Mixture 500 g","Savoury",500,10,150,105,5,"2106",90,250,240),
 ("P05","Potato Chips 100 g","Chips",100,30,35,25,5,"2005",60,700,900),
 ("P06","Banana Chips 200 g","Chips",200,20,75,52,5,"2008",60,500,520),
 ("P07","Mysore Pak 250 g","Sweets",250,20,160,110,5,"1704",30,300,320),
 ("P08","Besan Laddu 250 g","Sweets",250,20,140,95,5,"1704",30,250,260)]
products = [dict(product_id=a,product_name=b,category=c,net_weight_g=d,packets_per_carton=e,mrp=f,selling_rate=g,
                 gst_rate=h,hsn_code=i,shelf_life_days=j,safety_stock=k) for a,b,c,d,e,f,g,h,i,j,k,_ in PR]
prod = {p["product_id"]:p for p in products}
fg_open = {a:l for a,*_,l in PR}

# BOM header: product, batch output packets ; lines
BOM = {
 "P01":(200,[("RM01",40),("RM03",10),("RM04",1.2),("RM11",200),("RM15",10)]),
 "P02":(100,[("RM01",50),("RM03",12.5),("RM04",1.5),("RM12",100),("RM15",10)]),
 "P03":(240,[("RM02",24),("RM09",8),("RM16",6),("RM03",13),("RM04",1.4),("RM10",0.8),("RM11",240),("RM15",12)]),
 "P04":(100,[("RM02",25),("RM09",8),("RM16",7),("RM03",13.5),("RM04",1.5),("RM10",0.8),("RM12",100),("RM15",10)]),
 "P05":(300,[("RM05",120),("RM03",12),("RM04",0.6),("RM10",0.3),("RM13",300),("RM15",10)]),
 "P06":(200,[("RM06",100),("RM03",14),("RM04",0.5),("RM11",200),("RM15",10)]),
 "P07":(160,[("RM02",10),("RM07",20),("RM08",12),("RM14",160),("RM15",8)]),
 "P08":(160,[("RM02",16),("RM07",16),("RM08",8),("RM14",160),("RM15",8)])}
bom_header=[]; bom_lines=[]
for i,(p,(out,lines)) in enumerate(BOM.items(),1):
    bom_header.append(dict(bom_id=f"BOM{i:02d}",product_id=p,version="v1",batch_output_packets=out,
        batch_output_kg=out*prod[p]["net_weight_g"]/1000,effective_from="2026-04-01",is_active=1))
    for j,(r,q) in enumerate(lines,1):
        bom_lines.append(dict(bom_line_id=f"BOM{i:02d}-{j}",bom_id=f"BOM{i:02d}",product_id=p,rm_id=r,
            rm_name=rm[r]["rm_name"],qty_per_batch=q,uom=rm[r]["uom"],
            qty_per_packet=round(q/out,5)))
bom_id = {b["product_id"]:b["bom_id"] for b in bom_header}

# ---------------- STATE ----------------
rm_stock = dict(rm_open); fg_stock = dict(fg_open)
rm_value_rate = {k:rm[k]["std_rate"] for k in rm}   # weighted average cost
rm_ledger=[]; fg_ledger=[]
def rm_move(d,r,typ,ref,qin,qout,rate):
    rm_ledger.append(dict(txn_date=d,rm_id=r,txn_type=typ,reference_no=ref,qty_in=r3(qin),qty_out=r3(qout),
        rate=r2(rate),balance_qty=r3(rm_stock[r])))
def fg_move(d,p,typ,ref,qin,qout):
    fg_ledger.append(dict(txn_date=d,product_id=p,txn_type=typ,reference_no=ref,qty_in=qin,qty_out=qout,balance_qty=fg_stock[p]))
for r in rm: rm_move(START,r,"OPENING","OB-2026-08",rm_stock[r],0,rm_value_rate[r])
for p in prod: fg_move(START,p,"OPENING","OB-2026-08",fg_stock[p],0)

orders=[]; order_items=[]; invoices=[]; invoice_items=[]; dispatches=[]; payments=[]
purchase_orders=[]; purchase_items=[]; supplier_payments=[]; production=[]; prod_consumption=[]; expenses=[]
open_po=[]  # (receive_date, po_no, rm, qty, rate)
pending_orders=[]  # verified order dicts awaiting dispatch
oseq=pseq=bseq=iseq=payseq=poseq=dseq=spseq=0

# demand weights per product
pw = {"P01":22,"P02":9,"P03":20,"P04":8,"P05":16,"P06":11,"P07":7,"P08":7}
seasonal = lambda d: 1.0 + (0.45 if date(2026,10,10)<=d<=date(2026,10,31) else 0) + (0.15 if d.month==9 else 0)  # Diwali on 8-Nov-2026 build-up
order_channel = ["Mobile App"]*7+["WhatsApp (entered by admin)"]*2+["Phone call (entered by admin)"]

d = START
while d <= END:
    sunday = d.weekday()==6
    # 1. receive purchases
    for po in [x for x in open_po if x[0]==d]:
        _,po_no,r,q,rate = po; open_po.remove(po)
        old=rm_stock[r]; rm_stock[r]+=q
        rm_value_rate[r] = (old*rm_value_rate[r]+q*rate)/rm_stock[r]
        rm_move(d,r,"PURCHASE",po_no,q,0,rate)
        for pi in purchase_items:
            if pi["po_no"]==po_no and pi["rm_id"]==r: pi["received_qty"]=q; pi["received_date"]=d
        for ph in purchase_orders:
            if ph["po_no"]==po_no: ph["status"]="Received"; ph["grn_date"]=d
    if not sunday:
        # 2. new orders
        n_orders = max(1,int(random.gauss(6*seasonal(d),1.6)))
        for _ in range(n_orders):
            c = random.choice(customers); oseq+=1; ono=f"SO-{oseq:05d}"
            dist = c["customer_type"]=="Distributor"
            nl = random.randint(2,5) if dist else random.randint(1,3)
            prods = random.sample(list(pw), k=nl, counts=None) if False else []
            while len(prods)<nl:
                p=random.choices(list(pw),weights=list(pw.values()))[0]
                if p not in prods: prods.append(p)
            cancel = random.random()<0.03
            o=dict(order_no=ono,order_date=d,order_time=f"{random.randint(9,18):02d}:{random.choice(['05','12','20','34','41','55'])}",
                   customer_id=c["customer_id"],salesman_id=c["salesman_id"],channel=random.choice(order_channel),
                   status="Cancelled" if cancel else "Verified",verified_by="U01",verified_date=d,
                   remarks="Customer cancelled - duplicate order" if cancel else "")
            orders.append(o); lines=[]
            for p in prods:
                ppc=prod[p]["packets_per_carton"]
                cart = random.randint(2,8) if dist else random.randint(1,3)
                cart = max(1,round(cart*seasonal(d)))
                q=cart*ppc
                order_items.append(dict(order_no=ono,product_id=p,qty_packets=q,rate=prod[p]["selling_rate"],
                                        line_amount=r2(q*prod[p]["selling_rate"])))
                lines.append((p,q))
            if not cancel: pending_orders.append((o,lines,c))
        # 3. production planning (max 7 batches/day, max 2 per product)
        demand = {p:0 for p in prod}
        for o,lines,c in pending_orders:
            for p,q in lines: demand[p]+=q
        need = {p: demand[p]+prod[p]["safety_stock"]-fg_stock[p] for p in prod}
        batches_today=0
        for p in sorted(need,key=lambda k:-need[k]/BOM[k][0]):
            nb = min(2, math.ceil(max(0,need[p])/BOM[p][0]))
            for _ in range(nb):
                if batches_today>=7: break
                out,lines = BOM[p]
                # actual issue (variance on bulk ingredients)
                issue={}
                for r,q in lines:
                    if rm[r]["category"]=="Packing Material": f=random.uniform(1.0,1.015)
                    elif r=="RM03": f=random.uniform(0.99,1.06)
                    else: f=random.uniform(0.995,1.03)
                    aq = math.ceil(q*f) if rm[r]["uom"]=="pcs" else r3(q*f)
                    issue[r]=(q,aq)
                if any(rm_stock[r]<aq for r,(q,aq) in issue.items()):
                    continue  # material shortage -> batch not started
                bseq+=1; bno=f"PB-{bseq:05d}"
                anomaly = random.random()<0.04
                yld = random.uniform(0.82,0.88) if anomaly else random.uniform(0.94,0.995)
                actual = int(out*yld)
                reason = random.choice(["Oil over-heated, burnt batch","Power cut during frying","Dough moisture high - breakage",
                                        "Sealing machine fault - pouch leakage"]) if anomaly else \
                         random.choice(["Normal breakage","Normal breakage","Normal breakage","Under-weight packets rejected","Sealing rejects","Normal frying loss"])
                mcost=0
                for r,(q,aq) in issue.items():
                    rate=rm_value_rate[r]; rm_stock[r]-=aq; mcost+=aq*rate
                    rm_move(d,r,"PRODUCTION ISSUE",bno,0,aq,rate)
                    prod_consumption.append(dict(batch_no=bno,production_date=d,product_id=p,rm_id=r,
                        standard_qty=q,actual_qty_issued=aq,variance_qty=r3(aq-q),
                        variance_pct=round((aq-q)/q*100,2),rate=r2(rate),actual_cost=r2(aq*rate)))
                fg_stock[p]+=actual; fg_move(d,p,"PRODUCTION",bno,actual,0)
                production.append(dict(batch_no=bno,production_date=d,product_id=p,bom_id=bom_id[p],shift=random.choice(["Day","Day","Night"]),
                    supervisor="Murugan K",expected_output_packets=out,actual_output_packets=actual,
                    wastage_packets=out-actual,wastage_kg=r3((out-actual)*prod[p]["net_weight_g"]/1000),
                    yield_pct=round(actual/out*100,2),wastage_reason=reason,material_cost=r2(mcost),
                    material_cost_per_packet=r2(mcost/actual),qc_status="Passed",
                    labour_hours=round(random.uniform(14,20),1)))
                batches_today+=1
        # 4. invoice & dispatch FIFO (only full orders)
        still=[]
        for o,lines,c in pending_orders:
            age=(d-o["order_date"]).days
            if age>=1 and all(fg_stock[p]>=q for p,q in lines):
                iseq+=1; ino=f"INV/26-27/{iseq:05d}"; dseq+=1; dno=f"DC-{dseq:05d}"
                inter = c["state"]!=STATE; tax=0; sub=0
                for p,q in lines:
                    rate=prod[p]["selling_rate"]; disc = 2.0 if c["customer_type"]=="Distributor" else 0.0
                    taxable=r2(q*rate*(1-disc/100)); g=prod[p]["gst_rate"]
                    cg = 0 if inter else r2(taxable*g/200); ig = r2(taxable*g/100) if inter else 0
                    invoice_items.append(dict(invoice_no=ino,product_id=p,hsn_code=prod[p]["hsn_code"],qty_packets=q,rate=rate,
                        discount_pct=disc,taxable_value=taxable,gst_rate=g,cgst=cg,sgst=cg,igst=ig,line_total=r2(taxable+2*cg+ig)))
                    sub+=taxable; tax+= 2*cg+ig
                    fg_stock[p]-=q; fg_move(d,p,"DISPATCH",ino,0,q)
                cgst=0 if inter else r2(sum(x["cgst"] for x in invoice_items if x["invoice_no"]==ino))
                igst=r2(sum(x["igst"] for x in invoice_items if x["invoice_no"]==ino))
                gross=r2(sub+2*cgst+igst); total=round(gross)
                due = d+timedelta(days=c["credit_days"])
                invoices.append(dict(invoice_no=ino,invoice_date=d,order_no=o["order_no"],customer_id=c["customer_id"],
                    place_of_supply=c["state"],supply_type="Inter-state (IGST)" if inter else "Intra-state (CGST+SGST)",
                    taxable_value=r2(sub),cgst=cgst,sgst=cgst,igst=igst,round_off=r2(total-gross),invoice_total=total,
                    due_date=due,generated_by="U01"))
                cartons=sum(math.ceil(q/prod[p]["packets_per_carton"]) for p,q in lines)
                dispatches.append(dict(dispatch_no=dno,dispatch_date=d,invoice_no=ino,order_no=o["order_no"],
                    vehicle_no=random.choice(["TN 37 CK 4521","TN 38 BZ 7710","TN 66 AH 3092"]),
                    driver_name=random.choice(["Mani","Raju","Kannan"]),no_of_cartons=cartons,
                    eway_bill_no=f"{random.randint(10**11,10**12-1)}" if total>50000 or inter else "",
                    delivery_status="Delivered"))
                o["status"]="Dispatched"; o["invoice_no"]=ino
            else: still.append((o,lines,c))
        pending_orders=still
        # 5. purchase reorders
        on_order={r:sum(x[3] for x in open_po if x[2]==r) for r in rm}
        new_pos={}
        for r in rm:
            if rm_stock[r]+on_order[r] < rm[r]["reorder_level"]*1.6:
                new_pos.setdefault(rm[r]["default_supplier_id"],[]).append(r)
        for v,rs in new_pos.items():
            poseq+=1; po_no=f"PO-{poseq:04d}"; tot_tax=0; tot=0
            lead=max(rm[r]["lead_time_days"] for r in rs)
            recv=d+timedelta(days=lead)
            if recv.weekday()==6: recv+=timedelta(days=1)
            for r in rs:
                q=rm[r]["reorder_qty"]*(1.3 if d>=date(2026,10,5) else 1)
                q=round(q) if rm[r]["uom"]!="pcs" else int(round(q,-2))
                drift = 1+ (d-START).days/92*random.uniform(0.0,0.06)  # mild price inflation
                rate=r2(rm[r]["std_rate"]*drift*random.uniform(0.97,1.04))
                taxable=r2(q*rate); g=rm[r]["gst_rate"]; gt=r2(taxable*g/100)
                purchase_items.append(dict(po_no=po_no,rm_id=r,ordered_qty=q,received_qty=0,received_date=None,uom=rm[r]["uom"],rate=rate,
                    taxable_value=taxable,gst_rate=g,cgst=r2(gt/2),sgst=r2(gt/2),line_total=r2(taxable+gt)))
                open_po.append((recv,po_no,r,q,rate)); tot+=taxable; tot_tax+=gt
            sup=[s for s in suppliers if s["supplier_id"]==v][0]
            purchase_orders.append(dict(po_no=po_no,po_date=d,supplier_id=v,supplier_invoice_no=f"{v}/{random.randint(1000,9999)}",
                expected_date=recv,grn_date=None,status="Ordered",taxable_value=r2(tot),cgst=r2(tot_tax/2),sgst=r2(tot_tax/2),
                total_amount=round(tot+tot_tax),itc_eligible="Yes" if sup["gstin"] else "No (unregistered supplier)",
                due_date=recv+timedelta(days=sup["credit_days"])))
    # 6. customer payments
    for inv in invoices:
        c=[x for x in customers if x["customer_id"]==inv["customer_id"]][0]
        if inv.get("_planned") is None:
            beh=c["payment_behaviour"]
            delay={"Prompt":random.randint(0,3),"Average":random.randint(3,12),"Slow":random.randint(15,40),"Defaulter":999}[beh]
            plan=[]
            if beh=="Defaulter":
                plan=[(inv["due_date"]+timedelta(days=random.randint(10,30)),0.4)] if random.random()<0.5 else []
            elif random.random()<0.15:  # part payments
                plan=[(inv["due_date"]+timedelta(days=delay),0.5),(inv["due_date"]+timedelta(days=delay+random.randint(7,20)),0.5)]
            else: plan=[(inv["due_date"]+timedelta(days=delay),1.0)]
            inv["_planned"]=plan; inv["_paid"]=0
        for pdt,frac in inv["_planned"]:
            if pdt==d:
                amt = inv["invoice_total"]-inv["_paid"] if frac==0.5 and inv["_paid"]>0 else round(inv["invoice_total"]*frac)
                if amt<=0: continue
                payseq+=1; inv["_paid"]+=amt
                payments.append(dict(receipt_no=f"RCPT-{payseq:05d}",receipt_date=d,customer_id=inv["customer_id"],invoice_no=inv["invoice_no"],
                    amount=amt,mode=random.choice(["UPI","UPI","NEFT","Cheque","Cash"]) if amt<200000 else "NEFT",
                    reference=f"UTR{random.randint(10**9,10**10-1)}",collected_by=c["salesman_id"],recorded_by="U04"))
    # supplier payments
    for po in purchase_orders:
        if po["status"]=="Received" and not po.get("_paid") and d>=po["due_date"]+timedelta(days=random.randint(0,4)):
            spseq+=1; po["_paid"]=1
            supplier_payments.append(dict(payment_no=f"SP-{spseq:04d}",payment_date=d,supplier_id=po["supplier_id"],po_no=po["po_no"],
                amount=po["total_amount"],mode="Cash" if po["supplier_id"]=="V04" else "NEFT",recorded_by="U04"))
    d+=timedelta(days=1)

# monthly physical stock count (stock audit) with small unexplained differences
stock_audit=[]
for mend in [date(2026,8,31),date(2026,9,30),date(2026,10,31)]:
    for r in rm:
        bal=0
        for x in rm_ledger:
            if x["rm_id"]==r and x["txn_date"]<=mend: bal=x["balance_qty"]
        diff = 0 if random.random()<0.6 else (r3(-bal*random.uniform(0.002,0.012)) if rm[r]["uom"]!="pcs" else -random.randint(5,60))
        stock_audit.append(dict(count_date=mend,item_type="Raw Material",item_id=r,system_qty=bal,physical_qty=r3(bal+diff),
            difference=r3(diff),counted_by="Selvi P",verified_by="Ramesh V",remarks="Spillage / handling loss" if diff else ""))
    for p in prod:
        bal=0
        for x in fg_ledger:
            if x["product_id"]==p and x["txn_date"]<=mend: bal=x["balance_qty"]
        diff = 0 if random.random()<0.7 else -random.randint(1,12)
        stock_audit.append(dict(count_date=mend,item_type="Finished Good",item_id=p,system_qty=bal,physical_qty=bal+diff,
            difference=diff,counted_by="Selvi P",verified_by="Ramesh V",remarks="Damaged / rat-bitten packets" if diff else ""))

# overheads
eseq=0
for m,mult in [(8,1.0),(9,1.08),(10,1.25)]:
    for cat,amt,gst,party in [("Factory wages",175000,0,"Payroll"),("Supervisor salary",35000,0,"Payroll"),("Electricity",29000,0,"TANGEDCO"),
                    ("LPG / Fuel for fryers",41000,5,"Indane Commercial LPG"),("Factory rent",30000,18,"Landlord"),
                    ("Machine maintenance",9000,18,"Local technician"),("Transport / Diesel",31000,0,"Fuel station"),
                    ("Office & admin",12000,18,"Various"),("Salesman commission",0,0,"Salesmen")]:
        eseq+=1
        a = amt*mult*random.uniform(0.95,1.05) if amt else 0
        if cat=="Salesman commission":
            tot=0
            for inv in invoices:
                if inv["invoice_date"].month==m:
                    s=[c for c in customers if c["customer_id"]==inv["customer_id"]][0]["salesman_id"]
                    tot+=inv["taxable_value"]*[x for x in salesmen if x["salesman_id"]==s][0]["commission_pct"]/100
            a=tot
        a=r2(a)
        expenses.append(dict(expense_id=f"EXP-{eseq:03d}",expense_date=date(2026,m,28 if m!=8 else 30),month=f"2026-{m:02d}",
            category=cat,cost_type="Manufacturing overhead" if cat in ("Factory wages","Supervisor salary","Electricity","LPG / Fuel for fryers","Factory rent","Machine maintenance") else "Selling & admin",
            paid_to=party,amount=a,gst_rate=gst,gst_amount=r2(a*gst/100),payment_mode="Bank"))

# ---------- finalise ----------
for inv in invoices:
    paid=sum(p["amount"] for p in payments if p["invoice_no"]==inv["invoice_no"])
    inv["amount_paid"]=paid; inv["balance_due"]=inv["invoice_total"]-paid
    inv["payment_status"]="Paid" if inv["balance_due"]<=0 else ("Partially Paid" if paid>0 else "Unpaid")
    inv.pop("_planned",None); inv.pop("_paid",None)
for po in purchase_orders:
    po["payment_status"]="Paid" if po.pop("_paid",None) else "Unpaid"
for o in orders:
    if o["status"]=="Verified": o["status"]="Pending Dispatch"
    o.setdefault("invoice_no","")

tables = dict(company=company,users=users,salesmen=salesmen,customers=customers,suppliers=suppliers,products=products,
    raw_materials=raw_materials,bom_header=bom_header,bom_lines=bom_lines,
    opening_stock_raw_material=[dict(as_on=START,rm_id=k,qty=v,rate=rm[k]["std_rate"],value=r2(v*rm[k]["std_rate"])) for k,v in rm_open.items()],
    opening_stock_finished_goods=[dict(as_on=START,product_id=k,qty=v) for k,v in fg_open.items()],
    sales_orders=orders,sales_order_items=order_items,invoices=invoices,invoice_items=invoice_items,dispatches=dispatches,
    customer_payments=payments,purchase_orders=purchase_orders,purchase_order_items=purchase_items,supplier_payments=supplier_payments,
    production_batches=production,production_material_consumption=prod_consumption,
    raw_material_stock_ledger=rm_ledger,finished_goods_stock_ledger=fg_ledger,monthly_stock_audit=stock_audit,expenses=expenses)
dfs={}
for k,v in tables.items():
    df=pd.DataFrame(v); dfs[k]=df
    df.to_csv(f"{OUT}/csv/{k}.csv",index=False)
    print(f"{k:38s}{len(df):6d}")
import pickle; pickle.dump(dfs,open("/home/claude/gen/dfs.pkl","wb"))
