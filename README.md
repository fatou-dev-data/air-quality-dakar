# Surveillance Qualité de l'Air — Dakar
Projet Big Data · Pipeline API Directe + ML Prédictif · Certification IA & Data Science

## Architecture
## Technologies
| Composant | Technologie |
|---|---|
| Stockage | Elasticsearch 8.13 |
| Visualisation | Kibana 8.13 |
| Modèle ML | Prophet (Meta) |
| Alertes | Flask + SendGrid |
| Déploiement | Docker Compose |

## Prérequis
- Docker + Docker Compose
- Python 3.9+
- Colima (Mac) ou Docker Desktop

## Installation

### 1. Cloner le projet
```bash
git clone https://github.com/votre-username/air-quality-dakar.git
cd air-quality-dakar
```

### 2. Configurer les variables
```bash
cp .env.example .env
# Éditez .env avec vos clés API
```

### 3. Démarrer l'infrastructure
```bash
docker compose up -d
```

### 4. Indexer les données historiques
```bash
python3 ml/indexer_historique.py
```

### 5. Lancer le modèle Prophet
```bash
python3 ml/prophet_model.py
```

### 6. Accéder aux services
- Kibana : http://localhost:5601
- Elasticsearch : http://localhost:9200
- API Alertes : http://localhost:5001

## Métriques ML Prophet
| Station | MAE | RMSE |
|---|---|---|
| ESMT Dakar | 6.47 | 9.37 |
| Dakar Plateau | 7.16 | 10.95 |
| Tivaoune Diacksao | 7.31 | 10.98 |
| Sénégal, Dakar | 12.67 | 26.32 |

## API Alertes Flask
| Route | Description |
|---|---|
| GET /health | Statut du service |
| GET /alerts | 20 dernières alertes |
| GET /test-alert | Déclencher une alerte test |
| GET /run-check | Forcer une vérification |

## Seuils d'alerte PM2.5
- Alerte ORANGE : > 75 µg/m³
- Alerte ROUGE : > 150 µg/m³
- Alerte préventive : Prophet prédit dépassement dans 6h

## Structure du projet
