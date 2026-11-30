# -*- coding: utf-8 -*-
import os, sqlite3, secrets
from datetime import datetime, date
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, send_file, abort
from werkzeug.security import generate_password_hash, check_password_hash

BASE=os.path.dirname(os.path.abspath(__file__))
DB=os.path.join(BASE,"data","nexa_gestion.db")
app=Flask(__name__)
app.secret_key=os.environ.get("NEXA_SECRET_KEY","NEXA-CHANGE-THIS-"+secrets.token_hex(16))

def connect():
    c=sqlite3.connect(DB); c.row_factory=sqlite3.Row; c.execute("PRAGMA foreign_keys=ON"); return c
def stamp(): return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
def money(v): return "{:,.0f} FCFA".format(float(v or 0)).replace(","," ")
app.template_filter("money")(money)
def init():
    c=connect()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,username TEXT UNIQUE,password TEXT,role TEXT);
    CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY,code TEXT UNIQUE,name TEXT,category TEXT,buy REAL,sell REAL,stock INTEGER,min_stock INTEGER,active INTEGER DEFAULT 1);
    CREATE TABLE IF NOT EXISTS customers(id INTEGER PRIMARY KEY,name TEXT,phone TEXT,address TEXT,balance REAL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS suppliers(id INTEGER PRIMARY KEY,name TEXT,phone TEXT,address TEXT,balance REAL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY,ref TEXT,created TEXT,customer_id INTEGER,total REAL,paid REAL,method TEXT);
    CREATE TABLE IF NOT EXISTS sale_items(id INTEGER PRIMARY KEY,sale_id INTEGER,product_id INTEGER,name TEXT,qty INTEGER,price REAL,total REAL);
    CREATE TABLE IF NOT EXISTS purchases(id INTEGER PRIMARY KEY,ref TEXT,created TEXT,supplier_id INTEGER,total REAL,paid REAL);
    CREATE TABLE IF NOT EXISTS purchase_items(id INTEGER PRIMARY KEY,purchase_id INTEGER,product_id INTEGER,name TEXT,qty INTEGER,cost REAL,total REAL);
    CREATE TABLE IF NOT EXISTS expenses(id INTEGER PRIMARY KEY,created TEXT,label TEXT,amount REAL,category TEXT,method TEXT);
    CREATE TABLE IF NOT EXISTS movements(id INTEGER PRIMARY KEY,created TEXT,direction TEXT,label TEXT,amount REAL,method TEXT);
    CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY,created TEXT,kind TEXT,account_id INTEGER,amount REAL,method TEXT);
    """)
    if not c.execute("SELECT id FROM users LIMIT 1").fetchone():
        c.execute("INSERT INTO users(username,password,role) VALUES(?,?,?)",("admin",generate_password_hash("Nexa2026!"),"admin"))
    c.commit(); c.close()
def auth(f):
    @wraps(f)
    def w(*a,**k):
        if not session.get("uid"): return redirect(url_for("login"))
        return f(*a,**k)
    return w
def ref(prefix): return prefix+"-"+datetime.now().strftime("%y%m%d%H%M%S%f")[:-3]
@app.context_processor
def globals_(): return {"app_name":"NEXA GESTION","username":session.get("username")}
@app.route("/login",methods=["GET","POST"])
def login():
    if request.method=="POST":
        c=connect(); u=c.execute("SELECT * FROM users WHERE username=?",(request.form.get("username",""),)).fetchone(); c.close()
        if u and check_password_hash(u["password"],request.form.get("password","")):
            session.clear(); session["uid"]=u["id"]; session["username"]=u["username"]; return redirect(url_for("home"))
        flash("Identifiant ou mot de passe incorrect.","danger")
    return render_template("login.html")
@app.route("/logout")
def logout(): session.clear(); return redirect(url_for("login"))
@app.route("/")
@auth
def home():
    c=connect(); day=date.today().isoformat()
    stats=c.execute("SELECT COUNT(*) n,COALESCE(SUM(total),0) total,COALESCE(SUM(paid),0) paid FROM sales WHERE substr(created,1,10)=?",(day,)).fetchone()
    products=c.execute("SELECT COUNT(*) n FROM products WHERE active=1").fetchone()["n"]
    alerts=c.execute("SELECT COUNT(*) n FROM products WHERE active=1 AND stock<=min_stock").fetchone()["n"]
    value=c.execute("SELECT COALESCE(SUM(stock*buy),0) v FROM products WHERE active=1").fetchone()["v"]
    recent=c.execute("SELECT s.*,COALESCE(c.name,'Client comptoir') customer FROM sales s LEFT JOIN customers c ON c.id=s.customer_id ORDER BY s.id DESC LIMIT 8").fetchall()
    low=c.execute("SELECT * FROM products WHERE active=1 AND stock<=min_stock ORDER BY stock LIMIT 8").fetchall(); c.close()
    return render_template("dashboard.html",stats=stats,products=products,alerts=alerts,value=value,recent=recent,low=low)
@app.route("/products",methods=["GET","POST"])
@auth
def products():
    c=connect()
    if request.method=="POST":
        try:
            c.execute("INSERT INTO products(code,name,category,buy,sell,stock,min_stock) VALUES(?,?,?,?,?,?,?)",
            (request.form.get("code") or None,request.form["name"].strip(),request.form.get("category",""),float(request.form.get("buy",0)),float(request.form.get("sell",0)),int(request.form.get("stock",0)),int(request.form.get("min_stock",0))))
            c.commit(); flash("Article ajouté.","success")
        except sqlite3.IntegrityError: flash("Code article déjà utilisé.","danger")
        except Exception: flash("Vérifiez les informations saisies.","danger")
        c.close(); return redirect(url_for("products"))
    rows=c.execute("SELECT * FROM products WHERE active=1 ORDER BY name").fetchall(); c.close()
    return render_template("products.html",rows=rows)
@app.route("/product/<int:pid>/archive",methods=["POST"])
@auth
def archive(pid):
    c=connect(); c.execute("UPDATE products SET active=0 WHERE id=?",(pid,)); c.commit(); c.close(); return redirect(url_for("products"))
@app.route("/contacts/<kind>",methods=["GET","POST"])
@auth
def contacts(kind):
    if kind not in ("customers","suppliers"): abort(404)
    title="Clients" if kind=="customers" else "Fournisseurs"; c=connect()
    if request.method=="POST":
        c.execute("INSERT INTO "+kind+"(name,phone,address) VALUES(?,?,?)",(request.form["name"],request.form.get("phone",""),request.form.get("address",""))); c.commit(); c.close(); return redirect(url_for("contacts",kind=kind))
    rows=c.execute("SELECT * FROM "+kind+" ORDER BY name").fetchall(); c.close()
    return render_template("contacts.html",rows=rows,kind=kind,title=title)
@app.route("/sale",methods=["GET","POST"])
@auth
def sale():
    c=connect(); prods=c.execute("SELECT * FROM products WHERE active=1 AND stock>0 ORDER BY name").fetchall(); clients=c.execute("SELECT * FROM customers ORDER BY name").fetchall()
    if request.method=="POST":
        try:
            lines=[]; total=0
            for pid,q in zip(request.form.getlist("pid"),request.form.getlist("qty")):
                if not pid: continue
                p=c.execute("SELECT * FROM products WHERE id=? AND active=1",(int(pid),)).fetchone(); q=int(q)
                if not p or q<1 or q>p["stock"]: raise ValueError("Stock insuffisant ou quantité incorrecte.")
                lines.append((p,q,q*p["sell"])); total+=q*p["sell"]
            if not lines: raise ValueError("Ajoutez au moins un article.")
            paid=float(request.form.get("paid") or total)
            if paid<0 or paid>total: raise ValueError("Montant encaissé invalide.")
            cid=request.form.get("customer_id") or None; method=request.form.get("method","Espèces"); r=ref("VTE")
            cur=c.cursor(); cur.execute("INSERT INTO sales(ref,created,customer_id,total,paid,method) VALUES(?,?,?,?,?,?)",(r,stamp(),cid,total,paid,method)); sid=cur.lastrowid
            for p,q,line in lines:
                cur.execute("INSERT INTO sale_items(sale_id,product_id,name,qty,price,total) VALUES(?,?,?,?,?,?)",(sid,p["id"],p["name"],q,p["sell"],line)); cur.execute("UPDATE products SET stock=stock-? WHERE id=?",(q,p["id"]))
            if cid and paid<total: cur.execute("UPDATE customers SET balance=balance+? WHERE id=?",(total-paid,cid))
            if paid: cur.execute("INSERT INTO movements(created,direction,label,amount,method) VALUES(?,?,?,?,?)",(stamp(),"Entrée","Vente "+r,paid,method))
            c.commit(); c.close(); return redirect(url_for("invoice",sid=sid))
        except Exception as e: c.rollback(); flash(str(e),"danger")
    c.close(); return render_template("sale.html",products=prods,clients=clients)
@app.route("/sales")
@auth
def sales():
    c=connect(); rows=c.execute("SELECT s.*,COALESCE(c.name,'Client comptoir') customer FROM sales s LEFT JOIN customers c ON c.id=s.customer_id ORDER BY s.id DESC").fetchall(); c.close(); return render_template("sales.html",rows=rows)
@app.route("/invoice/<int:sid>")
@auth
def invoice(sid):
    c=connect(); s=c.execute("SELECT s.*,COALESCE(c.name,'Client comptoir') customer FROM sales s LEFT JOIN customers c ON c.id=s.customer_id WHERE s.id=?",(sid,)).fetchone(); items=c.execute("SELECT * FROM sale_items WHERE sale_id=?",(sid,)).fetchall(); c.close()
    if not s: abort(404)
    return render_template("invoice.html",s=s,items=items)
@app.route("/purchase",methods=["GET","POST"])
@auth
def purchase():
    c=connect(); prods=c.execute("SELECT * FROM products WHERE active=1").fetchall(); sups=c.execute("SELECT * FROM suppliers").fetchall()
    if request.method=="POST":
        try:
            sid=int(request.form["supplier_id"]); lines=[]; total=0
            for pid,q,cost in zip(request.form.getlist("pid"),request.form.getlist("qty"),request.form.getlist("cost")):
                if not pid: continue
                p=c.execute("SELECT * FROM products WHERE id=?",(int(pid),)).fetchone(); q=int(q); cost=float(cost)
                if not p or q<1 or cost<0: raise ValueError("Ligne d'achat invalide.")
                lines.append((p,q,cost,q*cost)); total+=q*cost
            if not lines: raise ValueError("Ajoutez un article.")
            paid=float(request.form.get("paid",0)); 
            if paid<0 or paid>total: raise ValueError("Montant payé invalide.")
            r=ref("ACH"); cur=c.cursor(); cur.execute("INSERT INTO purchases(ref,created,supplier_id,total,paid) VALUES(?,?,?,?,?)",(r,stamp(),sid,total,paid)); aid=cur.lastrowid
            for p,q,cost,line in lines:
                cur.execute("INSERT INTO purchase_items(purchase_id,product_id,name,qty,cost,total) VALUES(?,?,?,?,?,?)",(aid,p["id"],p["name"],q,cost,line)); cur.execute("UPDATE products SET stock=stock+?,buy=? WHERE id=?",(q,cost,p["id"]))
            cur.execute("UPDATE suppliers SET balance=balance+? WHERE id=?",(total-paid,sid))
            if paid: cur.execute("INSERT INTO movements(created,direction,label,amount,method) VALUES(?,?,?,?,?)",(stamp(),"Sortie","Achat "+r,paid,request.form.get("method","Espèces")))
            c.commit(); flash("Approvisionnement enregistré.","success"); c.close(); return redirect(url_for("purchases"))
        except Exception as e: c.rollback(); flash(str(e),"danger")
    c.close(); return render_template("purchase.html",products=prods,suppliers=sups)
@app.route("/purchases")
@auth
def purchases():
    c=connect(); rows=c.execute("SELECT p.*,s.name supplier FROM purchases p LEFT JOIN suppliers s ON s.id=p.supplier_id ORDER BY p.id DESC").fetchall(); c.close(); return render_template("purchases.html",rows=rows)
@app.route("/expenses",methods=["GET","POST"])
@auth
def expenses():
    c=connect()
    if request.method=="POST":
        amount=float(request.form["amount"]); label=request.form["label"]; method=request.form.get("method","Espèces")
        if amount>0:
            c.execute("INSERT INTO expenses(created,label,amount,category,method) VALUES(?,?,?,?,?)",(stamp(),label,amount,request.form.get("category",""),method))
            c.execute("INSERT INTO movements(created,direction,label,amount,method) VALUES(?,?,?,?,?)",(stamp(),"Sortie","Dépense : "+label,amount,method)); c.commit()
        c.close(); return redirect(url_for("expenses"))
    rows=c.execute("SELECT * FROM expenses ORDER BY id DESC").fetchall(); c.close(); return render_template("expenses.html",rows=rows)
@app.route("/cash")
@auth
def cash():
    c=connect(); today=date.today().isoformat(); rows=c.execute("SELECT * FROM movements WHERE substr(created,1,10)=? ORDER BY id DESC",(today,)).fetchall()
    sums=c.execute("SELECT COALESCE(SUM(CASE WHEN direction='Entrée' THEN amount ELSE 0 END),0) ins,COALESCE(SUM(CASE WHEN direction='Sortie' THEN amount ELSE 0 END),0) outs FROM movements WHERE substr(created,1,10)=?",(today,)).fetchone(); c.close()
    return render_template("cash.html",rows=rows,sums=sums,today=today)
@app.route("/reports")
@auth
def reports():
    c=connect(); month=date.today().strftime("%Y-%m")
    sales=c.execute("SELECT COALESCE(SUM(total),0) total,COUNT(*) n FROM sales WHERE substr(created,1,7)=?",(month,)).fetchone()
    expenses=c.execute("SELECT COALESCE(SUM(amount),0) v FROM expenses WHERE substr(created,1,7)=?",(month,)).fetchone()["v"]
    stock=c.execute("SELECT COALESCE(SUM(stock*buy),0) v FROM products WHERE active=1").fetchone()["v"]
    best=c.execute("SELECT name,SUM(qty) qty,SUM(total) total FROM sale_items GROUP BY name ORDER BY qty DESC LIMIT 10").fetchall()
    debt=c.execute("SELECT COALESCE(SUM(balance),0) v FROM customers").fetchone()["v"]; supdebt=c.execute("SELECT COALESCE(SUM(balance),0) v FROM suppliers").fetchone()["v"]; c.close()
    return render_template("reports.html",month=month,sales=sales,expenses=expenses,stock=stock,best=best,debt=debt,supdebt=supdebt)
@app.route("/backup")
@auth
def backup(): return send_file(DB,as_attachment=True,download_name="NEXA_GESTION_sauvegarde.db")
@app.route("/password",methods=["GET","POST"])
@auth
def password():
    if request.method=="POST":
        c=connect(); u=c.execute("SELECT * FROM users WHERE id=?",(session["uid"],)).fetchone()
        old=request.form.get("old",""); new=request.form.get("new","")
        if not check_password_hash(u["password"],old): flash("Ancien mot de passe incorrect.","danger")
        elif len(new)<8 or new!=request.form.get("confirm",""): flash("Mot de passe trop court ou confirmation différente.","danger")
        else: c.execute("UPDATE users SET password=? WHERE id=?",(generate_password_hash(new),u["id"])); c.commit(); flash("Mot de passe modifié.","success")
        c.close()
    return render_template("password.html")
init()
if __name__=="__main__":
    print("NEXA GESTION : http://127.0.0.1:5000")
    app.run(host="0.0.0.0",port=5000,debug=False)
