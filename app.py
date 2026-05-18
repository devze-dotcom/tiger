import sqlite3
import mercadopago
from flask import Flask, request, jsonify
from flask_cors import CORS

app = Flask(__name__)
# O CORS permite que o frontend (HTML) se comunique com o backend (Python)
CORS(app)

DB_NAME = 'casino.db'

# ==========================================
# ⚠️ CREDENCIAIS DO MERCADO PAGO
# ==========================================
# Cole o seu Access Token de Teste abaixo:
MP_ACCESS_TOKEN = "" 
sdk = mercadopago.SDK(MP_ACCESS_TOKEN)

def init_db():
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    
    # Tabela de Usuários
    c.execute('''CREATE TABLE IF NOT EXISTS users (username TEXT PRIMARY KEY, cpf TEXT UNIQUE, password TEXT NOT NULL, balance REAL DEFAULT 0.0)''')
    
    # Tabela de Contas Bancárias (Saque)
    c.execute('''CREATE TABLE IF NOT EXISTS bank_accounts (username TEXT PRIMARY KEY, bank_name TEXT, agency TEXT, account_number TEXT, pix_key TEXT, FOREIGN KEY(username) REFERENCES users(username))''')
    
    # Tabela de Cartões (Depósito)
    c.execute('''CREATE TABLE IF NOT EXISTS credit_cards (username TEXT PRIMARY KEY, card_name TEXT, card_number TEXT, expiry_date TEXT, cvv TEXT, FOREIGN KEY(username) REFERENCES users(username))''')
    
    # Tabela de Pagamentos Pix Pendentes
    c.execute('''
        CREATE TABLE IF NOT EXISTS pending_deposits (
            payment_id TEXT PRIMARY KEY,
            username TEXT,
            amount REAL,
            status TEXT DEFAULT 'pending'
        )
    ''')
    
    # Inserir usuário Admin padrão
    c.execute("INSERT OR IGNORE INTO users (username, cpf, password, balance) VALUES ('admin', '000.000.000-00', '123', 10.0)")
    
    conn.commit()
    conn.close()
    print("[DB] Banco de dados SQLite inicializado com sucesso.")

init_db()

def get_db_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

# ==========================================
# ROTAS DE AUTENTICAÇÃO
# ==========================================
@app.route('/api/auth/register', methods=['POST'])
def register():
    data = request.get_json()
    username, cpf, password = data.get('username'), data.get('cpf'), data.get('password')
    if not username or not cpf or not password: 
        return jsonify({"success": False, "message": "Preencha todos os campos!"}), 400
    
    conn = get_db_connection()
    if conn.execute("SELECT * FROM users WHERE username = ? OR cpf = ?", (username, cpf)).fetchone():
        conn.close()
        return jsonify({"success": False, "message": "Usuário ou CPF já cadastrado!"}), 400
    
    conn.execute("INSERT INTO users (username, cpf, password, balance) VALUES (?, ?, ?, 10.0)", (username, cpf, password))
    conn.commit()
    conn.close()
    return jsonify({"success": True, "message": "Conta criada com sucesso!"}), 201

@app.route('/api/auth/login', methods=['POST'])
def login():
    data = request.get_json()
    username, password = data.get('username'), data.get('password')
    conn = get_db_connection()
    user = conn.execute("SELECT * FROM users WHERE username = ? AND password = ?", (username, password)).fetchone()
    conn.close()
    
    if user: return jsonify({"success": True, "username": user['username'], "balance": user['balance']}), 200
    return jsonify({"success": False, "message": "Usuário ou senha inválidos"}), 401

@app.route('/api/wallet/balance', methods=['POST'])
def get_balance():
    username = request.get_json().get('username')
    conn = get_db_connection()
    user = conn.execute("SELECT balance FROM users WHERE username = ?", (username,)).fetchone()
    conn.close()
    if user: return jsonify({"success": True, "balance": user['balance']}), 200
    return jsonify({"success": False}), 404

# ==========================================
# ROTAS DO JOGO (SALDO)
# ==========================================
@app.route('/api/wallet/bet', methods=['POST'])
def place_bet():
    data = request.get_json()
    username, amount = data.get('username'), data.get('amount')
    conn = get_db_connection()
    user = conn.execute("SELECT balance FROM users WHERE username = ?", (username,)).fetchone()
    
    if not user: return jsonify({"success": False, "message": "Usuário não encontrado"}), 404
    if user['balance'] < amount: return jsonify({"success": False, "message": "Saldo insuficiente"}), 400
    
    new_balance = user['balance'] - amount
    conn.execute("UPDATE users SET balance = ? WHERE username = ?", (new_balance, username))
    conn.commit()
    conn.close()
    return jsonify({"success": True, "newBalance": new_balance}), 200

@app.route('/api/wallet/win', methods=['POST'])
def add_win():
    data = request.get_json()
    username, amount = data.get('username'), data.get('amount')
    conn = get_db_connection()
    conn.execute("UPDATE users SET balance = balance + ? WHERE username = ?", (amount, username))
    conn.commit()
    new_balance = conn.execute("SELECT balance FROM users WHERE username = ?", (username,)).fetchone()['balance']
    conn.close()
    return jsonify({"success": True, "newBalance": new_balance}), 200

@app.route('/api/wallet/deposit', methods=['POST'])
def deposit():
    # Depósitos via cartão usam essa rota
    return add_win() 

# ==========================================
# ROTAS DE PIX (MERCADO PAGO)
# ==========================================
@app.route('/api/pix/create', methods=['POST'])
def create_pix():
    data = request.get_json()
    username = data.get('username')
    amount = float(data.get('amount'))

    # NOVIDADE: O Mercado Pago agora exige CPF, Nome e Email para gerar PIX!
    payment_data = {
        "transaction_amount": amount,
        "description": f"Deposito Fortune Tiger - {username}",
        "payment_method_id": "pix",
        "payer": {
            "email": "comprador.teste@email.com",
            "first_name": "João",
            "last_name": "Silva",
            "identification": {
                "type": "CPF",
                "number": "19119119100" # CPF de teste exigido pela API
            }
        }
    }

    try:
        result = sdk.payment().create(payment_data)
        payment = result["response"]

        # ISTO VAI IMPRIMIR O ERRO EXATO NO TEU TERMINAL (PRETO)
        print("====================================")
        print("RESPOSTA DA API DO MERCADO PAGO:")
        print(payment)
        print("====================================")

        if payment.get("status") in ["pending", "created"]:
            qr_base64 = payment["point_of_interaction"]["transaction_data"]["qr_code_base64"]
            copia_cola = payment["point_of_interaction"]["transaction_data"]["qr_code"]
            payment_id = str(payment["id"])

            conn = get_db_connection()
            conn.execute("INSERT OR REPLACE INTO pending_deposits (payment_id, username, amount, status) VALUES (?, ?, ?, 'pending')", (payment_id, username, amount))
            conn.commit()
            conn.close()

            return jsonify({
                "success": True,
                "copia_cola": copia_cola,
                "qr_image": f"data:image/jpeg;base64,{qr_base64}",
                "payment_id": payment_id
            }), 200
        else:
            # AGORA O ALERTA NO SITE VAI MOSTRAR O VERDADEIRO MOTIVO DO ERRO
            erro_mp = payment.get("message", "Erro desconhecido. Lê o teu terminal.")
            return jsonify({"success": False, "message": f"Recusado pelo MP: {erro_mp}"}), 400
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route('/api/pix/check', methods=['POST'])
def check_pix():
    payment_id = request.get_json().get('payment_id')
    conn = get_db_connection()
    pending = conn.execute("SELECT status FROM pending_deposits WHERE payment_id = ?", (payment_id,)).fetchone()
    conn.close()
    
    if pending and pending["status"] == "approved":
        return jsonify({"success": True, "status": "approved"}), 200
    return jsonify({"success": True, "status": "pending"}), 200

@app.route('/api/webhook/mercadopago', methods=['POST', 'GET'])
def mp_webhook():
    action = request.args.get("action") or (request.json and request.json.get("action"))
    data_id = request.args.get("data.id")
    
    if not data_id and request.json and "data" in request.json:
        data_id = request.json["data"].get("id")

    if action in ["payment.created", "payment.updated"] and data_id:
        # Confirma com o MP o status real
        payment_info = sdk.payment().get(data_id)
        payment = payment_info["response"]

        if payment.get("status") == "approved":
            conn = get_db_connection()
            pending = conn.execute("SELECT * FROM pending_deposits WHERE payment_id = ? AND status = 'pending'", (str(data_id),)).fetchone()

            if pending:
                username = pending["username"]
                amount = pending["amount"]
                
                # Deposita o saldo e atualiza status
                conn.execute("UPDATE users SET balance = balance + ? WHERE username = ?", (amount, username))
                conn.execute("UPDATE pending_deposits SET status = 'approved' WHERE payment_id = ?", (str(data_id),))
                conn.commit()
                print(f"[WEBHOOK] PIX de R$ {amount} confirmado para {username}!")
            conn.close()

    return "OK", 200

# ==========================================
# ROTAS DO CAIXA E CARTÃO
# ==========================================
@app.route('/api/bank/info', methods=['POST'])
def get_bank_info():
    username = request.get_json().get('username')
    conn = get_db_connection()
    bank = conn.execute("SELECT * FROM bank_accounts WHERE username = ?", (username,)).fetchone()
    conn.close()
    if bank: return jsonify({"success": True, "data": dict(bank)}), 200
    return jsonify({"success": True, "data": None}), 200

@app.route('/api/bank/save', methods=['POST'])
def save_bank_info():
    data = request.get_json()
    username, bank_name, agency, account_number, pix_key = data.get('username'), data.get('bank_name'), data.get('agency'), data.get('account_number'), data.get('pix_key')
    conn = get_db_connection()
    conn.execute('''REPLACE INTO bank_accounts (username, bank_name, agency, account_number, pix_key) VALUES (?, ?, ?, ?, ?)''', (username, bank_name, agency, account_number, pix_key))
    conn.commit()
    conn.close()
    return jsonify({"success": True, "message": "Conta salva!"}), 200

@app.route('/api/wallet/withdraw', methods=['POST'])
def withdraw():
    data = request.get_json()
    username, amount = data.get('username'), data.get('amount')
    if amount < 500: return jsonify({"success": False, "message": "O limite mínimo é R$ 500."}), 400
    
    conn = get_db_connection()
    user = conn.execute("SELECT balance FROM users WHERE username = ?", (username,)).fetchone()
    bank = conn.execute("SELECT * FROM bank_accounts WHERE username = ?", (username,)).fetchone()
    
    if not user: return jsonify({"success": False, "message": "Usuário não encontrado"}), 404
    if not bank: return jsonify({"success": False, "message": "Cadastre uma conta antes de sacar."}), 400
    if user['balance'] < amount: return jsonify({"success": False, "message": "Saldo insuficiente."}), 400
    
    new_balance = user['balance'] - amount
    conn.execute("UPDATE users SET balance = ? WHERE username = ?", (new_balance, username))
    conn.commit()
    conn.close()
    return jsonify({"success": True, "newBalance": new_balance, "message": "Saque em processamento!"}), 200

@app.route('/api/card/info', methods=['POST'])
def get_card_info():
    username = request.get_json().get('username')
    conn = get_db_connection()
    card = conn.execute("SELECT * FROM credit_cards WHERE username = ?", (username,)).fetchone()
    conn.close()
    if card: return jsonify({"success": True, "data": dict(card)}), 200
    return jsonify({"success": True, "data": None}), 200

@app.route('/api/card/save', methods=['POST'])
def save_card_info():
    data = request.get_json()
    username, card_name, card_number, expiry_date, cvv = data.get('username'), data.get('card_name'), data.get('card_number'), data.get('expiry_date'), data.get('cvv')
    conn = get_db_connection()
    conn.execute('''REPLACE INTO credit_cards (username, card_name, card_number, expiry_date, cvv) VALUES (?, ?, ?, ?, ?)''', (username, card_name, card_number, expiry_date, cvv))
    conn.commit()
    conn.close()
    return jsonify({"success": True, "message": "Cartão salvo!"}), 200

if __name__ == '__main__':
    print("Servidor Flask rodando na porta 5000...")
    app.run(debug=True, port=5000)