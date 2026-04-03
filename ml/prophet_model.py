import os, logging
import pandas as pd
import numpy as np
from datetime import datetime, timezone
from elasticsearch import Elasticsearch, helpers
from prophet import Prophet
from sklearn.metrics import mean_absolute_error, mean_squared_error
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), '..', '.env'))

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger(__name__)

ES_HOST       = os.getenv("ES_HOST", "http://localhost:9200")
ES_INDEX      = os.getenv("ES_INDEX", "air_quality_dakar_index")
ES_INDEX_PRED = os.getenv("ES_INDEX_PREDICTIONS", "air_quality_predictions")

POLLUTANT     = "pm25"
HORIZON_HOURS = 72

STATIONS_DAKAR = [
    "Dakar Plateau",
    "Dakar, Mairie Tivaoune Diacksao",
    "ESMT Dakar",
    "Sénégal, Dakar"
]

es = Elasticsearch(ES_HOST)

MAPPING_PRED = {
    "mappings": {
        "properties": {
            "timestamp":    {"type": "date"},
            "station":      {"type": "keyword"},
            "pollutant":    {"type": "keyword"},
            "yhat":         {"type": "float"},
            "yhat_lower":   {"type": "float"},
            "yhat_upper":   {"type": "float"},
            "model":        {"type": "keyword"},
            "generated_at": {"type": "date"}
        }
    }
}

def create_pred_index():
    try:
        es.indices.delete(index=ES_INDEX_PRED, ignore_unavailable=True)
    except:
        pass
    es.indices.create(index=ES_INDEX_PRED, body=MAPPING_PRED)
    log.info(f"Index {ES_INDEX_PRED} créé")

def extract_data(station, pollutant):
    log.info(f"Extraction : {station} / {pollutant}")
    query = {
        "query": {
            "bool": {
                "must": [
                    {"term": {"pollutant": pollutant}},
                    {"term": {"station":   station}}
                ]
            }
        },
        "sort": [{"timestamp": "asc"}],
        "size": 10000
    }
    resp = es.search(index=ES_INDEX, body=query)
    hits = resp['hits']['hits']
    if not hits:
        log.warning(f"Aucune donnée pour {station}")
        return None

    rows = [{"ds": h['_source']['timestamp'],
             "y":  h['_source']['value']} for h in hits]
    df = pd.DataFrame(rows)
    df['ds'] = pd.to_datetime(df['ds'], utc=True).dt.tz_localize(None)
    df = df.sort_values('ds').drop_duplicates('ds')
    log.info(f"  → {len(df)} points extraits")
    return df

def train_and_forecast(df, station):
    model = Prophet(
        yearly_seasonality=True,
        weekly_seasonality=True,
        daily_seasonality=True,
        interval_width=0.95
    )
    model.fit(df)

    future   = model.make_future_dataframe(periods=HORIZON_HOURS, freq='h')
    forecast = model.predict(future)

    merged = forecast[['ds','yhat']].merge(df, on='ds')
    mae  = mean_absolute_error(merged['y'], merged['yhat'])
    rmse = np.sqrt(mean_squared_error(merged['y'], merged['yhat']))
    log.info(f"  MAE={mae:.2f}  RMSE={rmse:.2f}")
    return forecast, mae, rmse

def index_predictions(forecast, station, pollutant):
    now = datetime.now(timezone.utc)

    # Prendre uniquement les HORIZON_HOURS dernières lignes = les prévisions futures
    future_forecast = forecast.tail(HORIZON_HOURS).copy()
    log.info(f"  Indexation de {len(future_forecast)} prévisions futures")

    def gen():
        for _, row in future_forecast.iterrows():
            ts = row['ds']
            if hasattr(ts, 'strftime'):
                ts_str = ts.strftime('%Y-%m-%dT%H:%M:%SZ')
            else:
                ts_str = str(ts)
            yield {
                "_index": ES_INDEX_PRED,
                "_source": {
                    "timestamp":    ts_str,
                    "station":      station,
                    "pollutant":    pollutant,
                    "yhat":         round(float(row['yhat']), 2),
                    "yhat_lower":   round(float(row['yhat_lower']), 2),
                    "yhat_upper":   round(float(row['yhat_upper']), 2),
                    "model":        "prophet",
                    "generated_at": now.strftime('%Y-%m-%dT%H:%M:%SZ')
                }
            }

    ok, errors = helpers.bulk(es, gen(), chunk_size=200,
                              raise_on_error=False, stats_only=False)
    if errors:
        log.warning(f"  Erreurs indexation : {errors[0]}")
    log.info(f"  {ok} prévisions indexées dans {ES_INDEX_PRED}")

if __name__ == "__main__":
    create_pred_index()
    results = []

    for station in STATIONS_DAKAR:
        df = extract_data(station, POLLUTANT)
        if df is None or len(df) < 100:
            log.warning(f"Pas assez de données pour {station}, ignoré")
            continue

        log.info(f"Entraînement Prophet : {station}")
        forecast, mae, rmse = train_and_forecast(df, station)
        index_predictions(forecast, station, POLLUTANT)
        results.append({"station": station, "MAE": round(mae,2), "RMSE": round(rmse,2)})

    log.info("\n=== MÉTRIQUES FINALES ===")
    for r in results:
        log.info(f"  {r['station']:<40} MAE={r['MAE']}  RMSE={r['RMSE']}")

    total = es.count(index=ES_INDEX_PRED)['count']
    log.info(f"Total prévisions dans ES : {total}")
