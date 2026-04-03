import os, logging
import pandas as pd
from elasticsearch import Elasticsearch, helpers
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), '..', '.env'))

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger(__name__)

ES_HOST  = os.getenv("ES_HOST", "http://localhost:9200")
ES_INDEX = os.getenv("ES_INDEX", "air_quality_dakar_index")

CSV_PATH = os.path.join(os.path.dirname(__file__), '..', 'data',
           'historique_senegal_20230905_20260325.csv')

es = Elasticsearch(ES_HOST)

MAPPING = {
    "mappings": {
        "properties": {
            "timestamp":  {"type": "date"},
            "station":    {"type": "keyword"},
            "pollutant":  {"type": "keyword"},
            "value":      {"type": "float"},
            "unit":       {"type": "keyword"},
            "aqi":        {"type": "integer"},
            "location":   {"type": "geo_point"},
            "source":     {"type": "keyword"}
        }
    }
}

def compute_aqi(pollutant, value):
    thresholds = {
        "pm25": [(0,12,0,50),(12.1,35.4,51,100),(35.5,55.4,101,150),
                 (55.5,150.4,151,200),(150.5,250.4,201,300)],
        "pm10": [(0,54,0,50),(55,154,51,100),(155,254,101,150),
                 (255,354,151,200),(355,424,201,300)],
    }
    key = pollutant.lower().replace(".", "").replace(" ", "")
    for lo_c, hi_c, lo_a, hi_a in thresholds.get(key, []):
        if lo_c <= value <= hi_c:
            return round(lo_a + (value - lo_c) * (hi_a - lo_a) / (hi_c - lo_c))
    return 0

def create_index():
    try:
        es.indices.delete(index=ES_INDEX, ignore_unavailable=True)
        log.info("Ancien index supprimé")
    except:
        pass
    es.indices.create(index=ES_INDEX, body=MAPPING)
    log.info(f"Index {ES_INDEX} créé")

def fix_timestamp(ts):
    """Convertit le timestamp en format ISO 8601 compatible ES."""
    try:
        dt = pd.to_datetime(ts, utc=True)
        return dt.strftime('%Y-%m-%dT%H:%M:%SZ')
    except:
        return None

def load_and_index():
    log.info("Lecture du CSV...")
    df = pd.read_csv(CSV_PATH)
    log.info(f"Total lignes CSV : {len(df)}")

    # Nettoyage
    df = df.dropna(subset=['value', 'timestamp_utc'])
    df = df[df['value'] >= 0]
    df = df[df['parameter'].isin(['pm25','pm10','pm1','no2','o3'])]

    # Conversion timestamp
    df['timestamp_clean'] = df['timestamp_utc'].apply(fix_timestamp)
    df = df.dropna(subset=['timestamp_clean'])
    log.info(f"Après nettoyage : {len(df)} lignes")

    # Vérification sur 3 lignes
    log.info(f"Exemple timestamp : {df['timestamp_clean'].iloc[0]}")

    def gen_docs():
        for _, row in df.iterrows():
            yield {
                "_index": ES_INDEX,
                "_source": {
                    "timestamp": row['timestamp_clean'],
                    "station":   str(row['location_name']).strip(),
                    "pollutant": row['parameter'],
                    "value":     float(row['value']),
                    "unit":      str(row.get('unit', 'µg/m³')),
                    "aqi":       compute_aqi(row['parameter'], float(row['value'])),
                    "location":  {
                        "lat": float(row['latitude']),
                        "lon": float(row['longitude'])
                    },
                    "source": "historique_csv"
                }
            }

    log.info("Indexation en cours... (patience 5-10 min)")
    ok, errors = helpers.bulk(
        es, gen_docs(),
        chunk_size=500,
        raise_on_error=False,
        stats_only=False
    )
    if errors:
        log.warning(f"Exemple d'erreur : {errors[0]}")
    log.info(f"Terminé : {ok} documents indexés, {len(errors)} erreurs")

if __name__ == "__main__":
    create_index()
    load_and_index()
    count = es.count(index=ES_INDEX)['count']
    log.info(f"TOTAL dans Elasticsearch : {count} documents")
