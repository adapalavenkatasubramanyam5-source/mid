import os, sqlite3, uuid, csv, io, secrets
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from flask import Flask, g, render_template, request, jsonify, session, redirect, url_for, Response
from werkzeug.security import generate_password_hash, check_password_hash
import boto3

app=Flask(__name__)
app.config.update(SECRET_KEY=os.environ.get('FLASK_SECRET_KEY','local-development-key-change-me'), SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax', SESSION_COOKIE_SECURE=os.environ.get('FLASK_ENV')=='production', PERMANENT_SESSION_LIFETIME=timedelta(hours=8))
DB=os.environ.get('SQLITE_PATH',str(Path(__file__).parent/'medistock.db'))
DYNAMO_TABLE=os.environ.get('DYNAMODB_TABLE','')
def table(): return boto3.resource('dynamodb',region_name=os.environ.get('AWS_REGION','ap-south-1')).Table(DYNAMO_TABLE)
def scan_items():
    t=table();items=[];args={}
    while True:
        page=t.scan(**args);items.extend(page.get('Items',[]));key=page.get('LastEvaluatedKey')
        if not key:break
        args={'ExclusiveStartKey':key}
    return items
def get_user(email):
    if DYNAMO_TABLE:return table().get_item(Key={'pk':'USER#'+email,'sk':'PROFILE'}).get('Item')
    x=connect().execute('SELECT * FROM users WHERE email=?',(email,)).fetchone();return dict(x) if x else None
def connect():
    if 'db' not in g:
        g.db=sqlite3.connect(DB); g.db.row_factory=sqlite3.Row
        g.db.executescript('''CREATE TABLE IF NOT EXISTS users(email TEXT PRIMARY KEY,name TEXT,password TEXT,role TEXT);
        CREATE TABLE IF NOT EXISTS medicines(id TEXT PRIMARY KEY,name TEXT,generic TEXT,category TEXT,batch TEXT,quantity INTEGER,unit TEXT,threshold INTEGER,expiry TEXT,supplier TEXT,location TEXT,notes TEXT,created TEXT,updated TEXT);
        CREATE TABLE IF NOT EXISTS movements(id TEXT PRIMARY KEY,medicine_id TEXT,name TEXT,kind TEXT,amount INTEGER,reason TEXT,actor TEXT,created TEXT);
        CREATE TABLE IF NOT EXISTS suppliers(id TEXT PRIMARY KEY,name TEXT,email TEXT,phone TEXT);''')
        if not g.db.execute('SELECT 1 FROM users').fetchone(): g.db.execute('INSERT INTO users VALUES(?,?,?,?)',('admin@medistock.local','MediStock Admin',generate_password_hash('ChangeMe123!'),'admin'))
        if not g.db.execute('SELECT 1 FROM medicines').fetchone():
            today=date.today()
            rows=[('Amoxicillin 500 mg','Amoxicillin','Antibiotics','AMX-2401',86,'capsules',30,210,'Aster Pharma','A-02'),('Metformin 850 mg','Metformin','Diabetes','MET-1138',24,'tablets',40,430,'Northstar Medical','B-04'),('Cetirizine 10 mg','Cetirizine','Allergy','CET-0834',12,'tablets',20,18,'Aster Pharma','A-08'),('Salbutamol inhaler','Salbutamol','Respiratory','SAL-5530',0,'units',15,90,'Crest Healthcare','C-01'),('Paracetamol 500 mg','Paracetamol','Pain relief','PAR-7621',184,'tablets',50,510,'Northstar Medical','B-02')]
            for r in rows: g.db.execute('INSERT INTO medicines VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(str(uuid.uuid4()),*r[:7],(today+timedelta(days=r[7])).isoformat(),*r[8:],'',stamp(),stamp()))
        g.db.commit()
    return g.db
def stamp(): return datetime.now(timezone.utc).isoformat()
@app.teardown_appcontext
def close_db(error=None):
    db=g.pop('db',None)
    if db: db.close()
@app.before_request
def csrf_check():
    if request.method in ('POST','PUT','DELETE') and request.endpoint not in ('login','register'):
        t=request.headers.get('X-CSRF-Token')
        if not t or not secrets.compare_digest(t,session.get('csrf','')): return jsonify(error='Session expired. Refresh and try again.'),400
def auth(fn):
    @wraps(fn)
    def wrapped(*args,**kwargs):
        if not session.get('email'): return jsonify(error='Please sign in.'),401
        return fn(*args,**kwargs)
    return wrapped
def meds():
    if DYNAMO_TABLE:
        out=[x for x in scan_items() if x.get('entity')=='medicine']
        for x in out:
            for k in ('quantity','threshold'):
                if k in x:x[k]=int(x[k])
        return out
    return [dict(x) for x in connect().execute('SELECT * FROM medicines ORDER BY name')]
def expiry_days(m):
    try:return (date.fromisoformat(m['expiry'][:10])-date.today()).days
    except (ValueError,TypeError):return 9999
def alerts(items):
    out=[]; warning=int(os.environ.get('EXPIRY_WARNING_DAYS','30'))
    for m in items:
        if int(m['quantity'])<=int(m['threshold']):out.append({'type':'low','medicine':m})
        d=expiry_days(m)
        if 0<=d<=warning:out.append({'type':'expiry','medicine':m,'days':d})
    return out
def notify_low_stock(m,was_low=False):
    topic=os.environ.get('SNS_TOPIC_ARN')
    if topic and not was_low and int(m['quantity'])<=int(m['threshold']):
        boto3.client('sns',region_name=os.environ.get('AWS_REGION','ap-south-1')).publish(TopicArn=topic,Subject='MediStock low-stock alert',Message=f"{m['name']} (batch {m['batch']}) has {m['quantity']} {m['unit']} remaining; minimum threshold is {m['threshold']}.")
@app.get('/login')
def login_page():return render_template('login.html')
@app.get('/')
def index():
    if not session.get('email'):return redirect(url_for('login_page'))
    session.setdefault('csrf',secrets.token_urlsafe(32))
    return render_template('index.html',user=session['name'],role=session['role'],csrf=session['csrf'],demo=not bool(DYNAMO_TABLE))
@app.post('/api/login')
def login():
    d=request.get_json() or {}; row=get_user(d.get('email','').lower().strip())
    if not row or not check_password_hash(row['password'],d.get('password','')):return jsonify(error='Email or password is incorrect.'),401
    session.clear();session.update(email=row['email'],name=row['name'],role=row['role'],csrf=secrets.token_urlsafe(32));return jsonify(ok=True)
@app.post('/api/register')
def register():
    d=request.get_json() or {}; email=d.get('email','').lower().strip();name=d.get('name','').strip();pw=d.get('password','')
    if not name or '@' not in email or len(pw)<10:return jsonify(error='Enter a name, valid email, and password of at least 10 characters.'),400
    if get_user(email):return jsonify(error='That email is already registered.'),409
    if DYNAMO_TABLE:table().put_item(Item={'pk':'USER#'+email,'sk':'PROFILE','entity':'user','email':email,'name':name,'password':generate_password_hash(pw),'role':'staff'})
    else:connect().execute('INSERT INTO users VALUES(?,?,?,?)',(email,name,generate_password_hash(pw),'staff'));connect().commit()
    session.clear();session.update(email=email,name=name,role='staff',csrf=secrets.token_urlsafe(32));return jsonify(ok=True)
@app.post('/api/logout')
@auth
def logout():session.clear();return jsonify(ok=True)
@app.get('/api/data')
@auth
def data():
    c=connect() if not DYNAMO_TABLE else None
    if DYNAMO_TABLE:
        items=scan_items();moves=[x for x in items if x.get('entity')=='movement'];suppliers=[x for x in items if x.get('entity')=='supplier']
        for x in moves:
            if 'amount' in x:x['amount']=int(x['amount'])
    else:moves=[dict(x) for x in c.execute('SELECT * FROM movements ORDER BY created DESC LIMIT 30')];suppliers=[dict(x) for x in c.execute('SELECT * FROM suppliers ORDER BY name')]
    return jsonify(medicines=meds(),alerts=alerts(meds()),movements=moves,suppliers=suppliers,warning_days=int(os.environ.get('EXPIRY_WARNING_DAYS','30')))
def validate(d):
    if not d.get('name','').strip() or not d.get('batch','').strip() or not d.get('expiry'):return 'Medicine name, batch, and expiry date are required.'
    try:
        if int(d['quantity'])<0 or int(d['threshold'])<0:raise ValueError()
        date.fromisoformat(d['expiry'][:10])
    except (ValueError,KeyError,TypeError):return 'Enter valid non-negative quantity and threshold, and a valid expiry date.'
@app.post('/api/medicines')
@auth
def create_medicine():
    d=request.get_json() or {};e=validate(d)
    if e:return jsonify(error=e),400
    fields=['name','generic','category','batch','quantity','unit','threshold','expiry','supplier','location','notes'];m={k:d.get(k,'') for k in fields};m.update(id=str(uuid.uuid4()),created=stamp(),updated=stamp())
    if DYNAMO_TABLE:m.update(pk='MED#'+m['id'],sk='DETAIL',entity='medicine');table().put_item(Item=m)
    else:c=connect();c.execute('INSERT INTO medicines VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',[m[k] for k in ['id']+fields]+[m['created'],m['updated']]);c.commit()
    notify_low_stock(m)
    return jsonify(medicine=m),201
@app.route('/api/medicines/<mid>',methods=['PUT','DELETE'])
@auth
def medicine(mid):
    if DYNAMO_TABLE:row=table().get_item(Key={'pk':'MED#'+mid,'sk':'DETAIL'}).get('Item');c=None
    else:c=connect();raw=c.execute('SELECT * FROM medicines WHERE id=?',(mid,)).fetchone();row=dict(raw) if raw else None
    if not row:return jsonify(error='Medicine not found.'),404
    if request.method=='DELETE':
        if session.get('role')!='admin':return jsonify(error='Administrator access required.'),403
        if DYNAMO_TABLE:table().delete_item(Key={'pk':'MED#'+mid,'sk':'DETAIL'})
        else:c.execute('DELETE FROM medicines WHERE id=?',(mid,));c.commit()
        return jsonify(ok=True)
    d=request.get_json() or {};e=validate(d)
    if e:return jsonify(error=e),400
    fields=['name','generic','category','batch','quantity','unit','threshold','expiry','supplier','location','notes'];m=dict(row);m.update({k:d.get(k,'') for k in fields});m['updated']=stamp()
    if DYNAMO_TABLE:m.update(pk='MED#'+mid,sk='DETAIL',entity='medicine');table().put_item(Item=m)
    else:c.execute('UPDATE medicines SET '+','.join(k+'=?' for k in fields+['updated'])+' WHERE id=?',[m[k] for k in fields+['updated']]+[mid]);c.commit()
    return jsonify(medicine=m)
@app.post('/api/medicines/<mid>/movement')
@auth
def movement(mid):
    if DYNAMO_TABLE:m=table().get_item(Key={'pk':'MED#'+mid,'sk':'DETAIL'}).get('Item');c=None
    else:c=connect();raw=c.execute('SELECT * FROM medicines WHERE id=?',(mid,)).fetchone();m=dict(raw) if raw else None
    d=request.get_json() or {}
    if not m:return jsonify(error='Medicine not found.'),404
    try:q=int(d.get('amount'));kind=d.get('kind');reason=d.get('reason','').strip()
    except (ValueError,TypeError,AttributeError):return jsonify(error='Enter a valid quantity.'),400
    if q<=0 or kind not in ('received','dispensed','adjusted'):return jsonify(error='Choose a valid update type and a quantity greater than zero.'),400
    if kind=='adjusted' and not reason:return jsonify(error='A reason is required for adjustments.'),400
    was_low=int(m['quantity'])<=int(m['threshold']);quantity=int(m['quantity'])+q if kind=='received' else int(m['quantity'])-q if kind=='dispensed' else q
    if quantity<0:return jsonify(error='Dispensed quantity cannot exceed current stock.'),400
    m['quantity']=quantity;m['updated']=stamp()
    move={'id':str(uuid.uuid4()),'medicine_id':mid,'name':m['name'],'kind':kind,'amount':q,'reason':reason,'actor':session['name'],'created':stamp()}
    if DYNAMO_TABLE:m.update(pk='MED#'+mid,sk='DETAIL',entity='medicine');table().put_item(Item=m);move.update(pk='MOVE#'+move['id'],sk='DETAIL',entity='movement');table().put_item(Item=move)
    else:c.execute('UPDATE medicines SET quantity=?,updated=? WHERE id=?',(quantity,m['updated'],mid));c.execute('INSERT INTO movements VALUES(?,?,?,?,?,?,?,?)',tuple(move[k] for k in ['id','medicine_id','name','kind','amount','reason','actor','created']));c.commit()
    m['quantity']=quantity;notify_low_stock(m,was_low);return jsonify(ok=True)
@app.get('/api/export.csv')
@auth
def export():
    out=io.StringIO();w=csv.writer(out);w.writerow(['Medicine','Generic','Category','Batch','Quantity','Unit','Threshold','Expiry','Supplier','Location','Status'])
    for m in meds():w.writerow([m[k] for k in ['name','generic','category','batch','quantity','unit','threshold','expiry','supplier','location']]+['Out of stock' if m['quantity']==0 else 'Low stock' if m['quantity']<=m['threshold'] else 'In stock'])
    return Response('\ufeff'+out.getvalue(),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename=medistock-inventory.csv'})
@app.get('/health')
def health():return {'status':'ok'}
if __name__=='__main__':app.run(host='0.0.0.0',port=int(os.environ.get('PORT',5000)))
