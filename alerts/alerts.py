"""
alerts.py
---------
Microservice Flask conforme au projet :
- Interroge Elasticsearch toutes les 5 minutes
- Seuils : PM2.5 > 75 µg/m³ (orange), > 150 µg/m³ (rouge)
- Alertes préventives : si Prophet prédit dépassement dans 6h
- Envoi email via SendGrid
- Journalisation dans index ES : air_quality_alerts
- Route /health pour vérifier que le service tourne
- Route /alerts pour voir les alertes déclenchées
"""

import os, logging
from datetime import datetime, timezone, timedelta
from flask import Flask, jsonify
from elasticsearch import Elasticsearch
from apscheduler.schedulers.background import BackgroundScheduler
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), '..', '.env'))

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger(__name__)

app = Flask(__name__)

ES_HOST           = os.getenv("ES_HOST", "http://localhost:9200")
ES_INDEX          = os.getenv("ES_INDEX", "air_quality_dakar_index")
ES_INDEX_PRED     = os.getenv("ES_INDEX_PREDICTIONS", "air_quality_predictions")
ES_INDEX_ALERTS   = "air_quality_alerts"
SENDGRID_API_KEY  = os.getenv("SENDGRID_API_KEY", "")
ALERT_EMAIL_FROM  = os.getenv("ALERT_EMAIL_FROM", "alerts@air-dakar.com")
ALERT_EMAIL_TO    = os.getenv("ALERT_EMAIL_TO", "")

SEUIL_ORANGE = 75.0
SEUIL_ROUGE  = 150.0

es = Elasticsearch(ES_HOST)

MAPPING_ALERTS = {
    "mappings": {
        "properties": {
            "timestamp":   {"type": "date"},
            "station":     {"type": "keyword"},
            "pollutant":   {"type": "keyword"},
            "value":       {"type": "float"},
            "niveau":      {"type": "keyword"},
            "type_alerte": {"type": "keyword"},
            "message":     {"type": "text"},
            "email_envoye":{"type": "boolean"}
        }
    }
}

def create_alerts_index():
    if not es.indices.exists(index=ES_INDEX_ALERTS):
        es.indices.create(index=ES_INDEX_ALERTS, body=MAPPING_ALERTS)
        log.info(f"Index {ES_INDEX_ALERTS} créé")

def send_email(sujet, contenu):
    """Envoi email via SendGrid."""
    if not SENDGRID_API_KEY or not ALERT_EMAIL_TO:
        log.warning("SendGrid non configuré — email non envoyé")
        return False
    try:
        from sendgrid import SendGridAPIClient
        from sendgrid.helpers.mail import Mail
        message = Mail(
            from_email=ALERT_EMAIL_FROM,
            to_emails=ALERT_EMAIL_TO,
            subject=sujet,
            plain_text_content=contenu
        )
        sg = SendGridAPIClient(SENDGRID_API_KEY)
        sg.send(message)
        log.info(f"Email envoyé : {sujet}")
        return True
    except Exception as e:
        log.error(f"Erreur envoi email : {e}")
        return False

def log_alert(station, pollutant, value, niveau, type_alerte, message):
    """Journalise l'alerte dans Elasticsearch."""
    doc = {
        "timestamp":    datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        "station":      station,
        "pollutant":    pollutant,
        "value":        value,
        "niveau":       niveau,
        "type_alerte":  type_alerte,
        "message":      message,
        "email_envoye": bool(SENDGRID_API_KEY and ALERT_EMAIL_TO)
    }
    es.index(index=ES_INDEX_ALERTS, document=doc)
    log.info(f"ALERTE {niveau} journalisée : {message}")

def verifier_mesures_actuelles():
    """Vérifie les dernières mesures PM2.5 par station."""
    log.info("Vérification des mesures actuelles PM2.5...")
    query = {
        "size": 0,
        "query": {
            "bool": {
                "must": [
                    {"term": {"pollutant": "pm25"}},
                    {"range": {"timestamp": {"gte": "now-2h"}}}
                ]
            }
        },
        "aggs": {
            "par_station": {
                "terms": {"field": "station", "size": 20},
                "aggs": {
                    "derniere_valeur": {"max": {"field": "value"}},
                    "derniere_date":   {"max": {"field": "timestamp"}}
                }
            }
        }
    }
    try:
        resp = es.search(index=ES_INDEX, body=query)
        buckets = resp['aggregations']['par_station']['buckets']
        for b in buckets:
            station = b['key']
            value   = b['derniere_valeur']['value']
            if value is None:
                continue
            if value > SEUIL_ROUGE:
                msg = f"ALERTE ROUGE : {station} — PM2.5={value:.1f} µg/m³ (seuil={SEUIL_ROUGE})"
                log_alert(station, "pm25", value, "ROUGE", "mesure_actuelle", msg)
                send_email(f"[ROUGE] Qualité Air Dakar — {station}", msg)
            elif value > SEUIL_ORANGE:
                msg = f"ALERTE ORANGE : {station} — PM2.5={value:.1f} µg/m³ (seuil={SEUIL_ORANGE})"
                log_alert(station, "pm25", value, "ORANGE", "mesure_actuelle", msg)
                send_email(f"[ORANGE] Qualité Air Dakar — {station}", msg)
    except Exception as e:
        log.error(f"Erreur vérification mesures : {e}")

def verifier_previsions_prophet():
    """Alertes préventives : si Prophet prédit dépassement dans les 6 prochaines heures."""
    log.info("Vérification prévisions Prophet (6h)...")
    maintenant   = datetime.now(timezone.utc)
    dans_6h      = (maintenant + timedelta(hours=6)).strftime('%Y-%m-%dT%H:%M:%SZ')
    maintenant_s = maintenant.strftime('%Y-%m-%dT%H:%M:%SZ')

    query = {
        "query": {
            "bool": {
                "must": [
                    {"term":  {"pollutant": "pm25"}},
                    {"range": {"timestamp": {"gte": maintenant_s, "lte": dans_6h}}},
                    {"range": {"yhat": {"gt": SEUIL_ORANGE}}}
                ]
            }
        },
        "size": 50
    }
    try:
        resp = es.search(index=ES_INDEX_PRED, body=query)
        hits = resp['hits']['hits']
        for h in hits:
            src     = h['_source']
            station = src.get('station', 'inconnue')
            yhat    = src.get('yhat', 0)
            ts      = src.get('timestamp', '')
            niveau  = "ROUGE_PRÉVENTIF" if yhat > SEUIL_ROUGE else "ORANGE_PRÉVENTIF"
            msg = (f"ALERTE PRÉVENTIVE {niveau} : {station} — "
                   f"Prophet prédit PM2.5={yhat:.1f} µg/m³ à {ts}")
            log_alert(station, "pm25", yhat, niveau, "prevision_prophet", msg)
            send_email(f"[PRÉV {niveau}] Qualité Air Dakar", msg)
        if hits:
            log.info(f"{len(hits)} alertes préventives déclenchées")
        else:
            log.info("Aucune alerte préventive Prophet")
    except Exception as e:
        log.error(f"Erreur vérification prévisions : {e}")

def cycle_alertes():
    """Cycle complet : mesures actuelles + prévisions Prophet."""
    verifier_mesures_actuelles()
    verifier_previsions_prophet()

# ── Routes Flask ────────────────────────────────────────────────────
@app.route('/health')
def health():
    return jsonify({"status": "ok", "service": "air-quality-alerts",
                    "timestamp": datetime.now(timezone.utc).isoformat()})

@app.route('/alerts')
def get_alerts():
    """Retourne les 20 dernières alertes journalisées."""
    try:
        resp = es.search(
            index=ES_INDEX_ALERTS,
            body={"sort": [{"timestamp": "desc"}], "size": 20}
        )
        alerts = [h['_source'] for h in resp['hits']['hits']]
        return jsonify({"count": len(alerts), "alerts": alerts})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/test-alert')
def test_alert():
    """Déclenche une alerte de test pour vérifier le pipeline."""
    log_alert(
        station="Dakar Plateau",
        pollutant="pm25",
        value=85.0,
        niveau="ORANGE",
        type_alerte="test",
        message="TEST ALERTE : PM2.5=85.0 µg/m³ — vérification du pipeline"
    )
    return jsonify({"status": "alerte test déclenchée", "niveau": "ORANGE",
                    "valeur": 85.0})

@app.route('/run-check')
def run_check():
    """Force un cycle de vérification immédiat."""
    cycle_alertes()
    return jsonify({"status": "vérification lancée"})

if __name__ == "__main__":
    create_alerts_index()

    # Scheduler : vérification toutes les 5 minutes
    scheduler = BackgroundScheduler()
    scheduler.add_job(cycle_alertes, 'interval', minutes=5)
    scheduler.start()
    log.info("Scheduler démarré — vérification toutes les 5 minutes")

    # Premier cycle immédiat
    cycle_alertes()

    # Démarrage Flask
    app.run(host='0.0.0.0', port=5001, debug=False)
