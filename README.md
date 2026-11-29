# mono_micro
# 🚀 Mono-Micro — Conseiller Interactif de Décomposition Monolithe vers Microservices

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?style=flat&logo=fastapi&logoColor=white)
![Neo4j](https://img.shields.io/badge/Neo4j-5_Community-008CC1?style=flat&logo=neo4j&logoColor=white)
![Tree-sitter](https://img.shields.io/badge/Tree--sitter-Java_AST-2ea44f?style=flat)
![NetworkX](https://img.shields.io/badge/NetworkX-Louvain-orange?style=flat)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?style=flat&logo=docker&logoColor=white)

> **Plateforme d'analyse statique, de modélisation en graphe et d'aide à la décision pour la migration de monolithes Java/Spring Boot vers une architecture Microservices.**

---

## 🎯 Présentation du Projet

La migration d'une application monolithique vers des microservices est une opération critique : un découpage mal maîtrisé conduit à un **« monolithe distribué »** (dépendances circulaires, jointures SQL brisées, transactions distribuées complexes).

**Mono-Micro** agit comme un **conseiller interactif d'architecture (*Human-in-the-Loop*)** qui :
1. **Analyse statiquement** le code source Java/Spring Boot via un arbre syntaxique abstrait (**AST Tree-sitter**) sans recourir à des expressions régulières fragiles.
2. **Modélise** les classes, couches Spring, tables SQL, routes HTTP, annotations `@Transactional` et relations JPA dans une base de données orientée graphe (**Neo4j 5**).
3. **Propose des microservices candidats** grâce à l'algorithme de détection de communautés pondéré **Louvain (NetworkX)**, après filtrage du *Shared Kernel* (`@MappedSuperclass`) et de l'infrastructure.
4. **Évalue quantitativement** chaque découpage (Modularité $Q$, Cohésion, Couplage inter-services) et **détecte automatiquement les risques architecturaux** (dépendances circulaires, ruptures de clés étrangères JPA, frontières transactionnelles).

---

## 🏗️ Architecture Technique

### Pipeline de Traitement

```mermaid
flowchart LR
    A["Code Source Java<br/>(Spring Boot)"] --> B["Analyseur AST 2 Passes<br/>(Tree-sitter)"]
    B --> C[("Graphe de Dépendances<br/>(Neo4j 5)")]
    C --> D["Clustering Pondéré<br/>(NetworkX / Louvain)"]
    D --> E["Audit & Risques<br/>(Cycles, JPA, Transactions)"]
    E -.-> F["Couche Sémantique IA<br/>(Ollama Local)"]
    F -.-> G["Interface Graphique<br/>(React Flow)"]
```

### Structure du Dépôt

```text
mono_micro/
├── docker-compose.yml          # Conteneur Neo4j 5 Community (ports 7474 & 7687)
├── .gitignore                  # Exclusions Python, venv, .env et monolithes locaux
├── README.md                   # Documentation du projet
└── backend/
    ├── requirements.txt        # Dépendances Python (FastAPI, Tree-sitter, Neo4j, NetworkX)
    ├── .env                    # Variables d'environnement locales (non versionné)
    └── app/
        ├── __init__.py
        ├── main.py             # API REST FastAPI (/health, /analyze, /graph, /cluster)
        ├── database.py         # Driver officiel Neo4j (connexion Bolt & gestion de session)
        ├── analyzer.py         # Parseur AST Java 2 passes (couches, routes HTTP, JPA, @Transactional)
        ├── graph_store.py      # Persistance par lots Cypher UNWIND & contrainte d'unicité Neo4j 5
        └── clustering.py       # Moteur Louvain, métriques Q/cohésion et détection des risques
```

### Stack Technique

| Couche | Technologie | Rôle dans la plateforme |
| :--- | :--- | :--- |
| **API Backend** | FastAPI + Uvicorn | Exposition des endpoints REST + documentation interactive Swagger (`/docs`) |
| **Analyse Statique** | `tree-sitter` + `tree-sitter-java` | Parsing AST fiable des classes, méthodes, annotations, routes HTTP et relations JPA |
| **Base Graphe** | Neo4j 5 Community (Docker) | Stockage des nœuds `:JavaClass`, arêtes pondérées `:DEPENDS_ON` et affectations de clusters |
| **Graph Mining** | NetworkX (Louvain) | Détection de communautés pondérées, calcul de modularité $Q$ et détection de cycles |
| **IA Locale *(à venir)*** | Ollama (`qwen2.5-coder:3b`) | Nommage sémantique DDD (*Bounded Contexts*) et recommandations de refactoring |
| **Frontend *(à venir)*** | React + Vite + React Flow | Visualisation interactive du graphe, curseur de granularité et réaffectation manuelle |

---

## 📍 État d'Avancement

| Fonctionnalité | Statut | Détails |
| :--- | :---: | :--- |
| **Infrastructure Backend & Graphe** | ✅ Terminé | Docker Compose Neo4j 5, API FastAPI avec CORS, endpoint `/health`. |
| **Analyseur AST Java & Persistance** | ✅ Terminé | Parseur 2 passes (`analyzer.py`), pondération des dépendances, écriture par lots Cypher (`graph_store.py`), endpoints `POST /analyze` et `GET /graph/{project_id}`. |
| **Moteur Louvain & Métriques** | ✅ Terminé | Filtrage *Shared Kernel* & *Infrastructure*, paramètre de granularité `resolution`, calcul de modularité $Q$ et cohésion, endpoint `POST /cluster`. |
| **Audit Architectural & Risques** | ✅ Terminé | Extraction des routes HTTP, tables `@Table`, relations JPA (`@OneToMany`, `@ManyToOne`, `@ManyToMany`), `@Transactional`, contrainte d'unicité Neo4j 5, détection des **dépendances circulaires** et des **risques de migration**. |
| **Couche Sémantique IA (LLM Local)** | ⏳ En cours | Intégration Ollama (`qwen2.5-coder:3b`) pour le nommage DDD, la description métier et le niveau de maturité d'extraction. |
| **Dashboard Interactif (React Flow)** | 📋 Planifié | Graphe coloré par service, curseur `resolution` temps réel, panneau des risques et déplacement manuel de classes. |
| **RAG Patterns & Assistant** | 📋 Planifié | Base de connaissances de patterns de migration (*Strangler Fig*, *Saga*, *Outbox*, *Shared Kernel*) et assistant relié au graphe Neo4j. |

---

## 📊 Résultats Expérimentaux (Benchmark : Spring PetClinic)

Testé sur le monolithe Java de référence **Spring PetClinic** (`src/main/java`, tests exclus) :

* **Extraction AST (`POST /analyze`) :** `30` fichiers scannés → **`25` classes**, **`39` dépendances pondérées**, **`17` routes HTTP**, **`4` relations JPA** et **`1` classe transactionnelle** (`VetRepository`).
* **Découverte Louvain (`POST /cluster`, `resolution = 1.0`) :** Modularité globale **$Q = 0.4709$**, **`3` microservices candidats**, `5` arêtes inter-services, **`1` dépendance circulaire** et **`5` risques détectés**.

| Service Candidat | Classes | Tables SQL | Routes HTTP | Cohésion | Diagnostic Automatique |
| :--- | :---: | :--- | :---: | :---: | :--- |
| **`ms-1` (`owner-pet-service`)** | 7 | `owners`, `pets`, `visits` | 9 routes | `0.714` | Cœur métier dense ; couplé à `ms-3` via `Pet → PetType`. |
| **`ms-2` (`specialty-vet-service`)** | 6 | `vets`, `specialties` | 2 routes | **`1.000`** | **Candidat prioritaire (0 couplage externe)** — prêt pour extraction *Strangler Fig*. |
| **`ms-3` (`pettype-service`)** | 4 | `types` | 4 routes | `0.545` | **Alerte cycle (`ms-1 ↔ ms-3`)** : `PetController` accède directement à `Owner` et `OwnerRepository`. |

> **Classes isolées automatiquement avant clustering :**
> * **Shared Kernel (3) :** `BaseEntity`, `NamedEntity`, `Person` (`@MappedSuperclass`) — séparées en bibliothèque partagée pour éviter de fusionner tout le graphe par héritage.
> * **Infrastructure / Système (5) :** `PetClinicApplication`, `CacheConfiguration`, `WebConfiguration`, `CrashController`, `WelcomeController`.

---

## ⚙️ Installation et Exécution

### 1. Prérequis

* **Git** (2.40+)
* **Python** (3.11+ ; testé sur Python 3.14)
* **Docker Desktop** (avec Docker Compose)

### 2. Cloner le dépôt et le monolithe de test

```powershell
git clone [https://github.com/jetskos/mono_micro.git](https://github.com/jetskos/mono_micro.git)
cd mono_micro

# Cloner Spring PetClinic dans le dossier de test (ignoré par Git)
mkdir sample-monoliths
git clone [https://github.com/spring-projects/spring-petclinic.git](https://github.com/spring-projects/spring-petclinic.git) sample-monoliths/spring-petclinic
```

### 3. Configurer les variables d'environnement

Créez un fichier **`backend/.env`** :

```env
NEO4J_URI=bolt://localhost:7687
NEO4J_USER=neo4j
NEO4J_PASSWORD=password123
```

### 4. Démarrer Neo4j (Docker)

Depuis la racine du projet (`mono_micro/`) :

```powershell
docker compose up -d
```

* **Neo4j Browser :** [http://localhost:7474](http://localhost:7474) (`neo4j` / `password123`)
* **Vérification :** `docker ps` doit afficher le conteneur `migrator_neo4j` avec le statut `Up`.

### 5. Installer et lancer le backend FastAPI

```powershell
cd backend

# Créer et activer l'environnement virtuel (Windows PowerShell)
python -m venv venv
.\venv\Scripts\Activate.ps1

# Installer les dépendances
pip install -r requirements.txt

# Lancer le serveur en mode développement
uvicorn app.main:app --reload
```

* **API :** [http://127.0.0.1:8000](http://127.0.0.1:8000)
* **Swagger UI :** [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

---

## 🧪 Guide d'Utilisation Rapide

### Endpoints REST

| Méthode | Endpoint | Description |
| :---: | :--- | :--- |
| `GET` | `/health` | Vérifie l'état de l'API et la connexion active à Neo4j. |
| `POST` | `/analyze` | Parse un monolithe Java avec Tree-sitter et sauvegarde son graphe dans Neo4j. |
| `GET` | `/graph/{project_id}` | Retourne le graphe complet (nœuds, propriétés, `cluster_id` et arêtes) en JSON. |
| `POST` | `/cluster` | Exécute Louvain, calcule les métriques et détecte les risques de migration. |

### Scénario de test rapide (Swagger UI)

1. **Analyser Spring PetClinic (`POST /analyze`) :**
   ```json
   {
     "project_id": "spring-petclinic"
   }
   ```
2. **Découvrir les microservices et auditer les risques (`POST /cluster`) :**
   ```json
   {
     "project_id": "spring-petclinic",
     "resolution": 1.0
   }
   ```
   *(Testez `resolution: 1.5` pour obtenir un découpage plus fin et observer l'impact sur la modularité et les risques.)*

3. **Visualiser le graphe dans Neo4j Browser ([http://localhost:7474](http://localhost:7474)) :**
   ```cypher
   MATCH (n:JavaClass {project_id: "spring-petclinic"})
   OPTIONAL MATCH (n)-[r:DEPENDS_ON]->(m)
   RETURN n, r, m
   ```
