# artpull

Pull artwork from museum and open-access sources, tag it with colour analysis
from the frame library, and push it to a monbooru gallery.

## Setup

```
cp .env.example .env
# set MONBOORU_URL and MONBOORU_TOKEN (monbooru API token)
pip install -r requirements.txt
pip install ./frame/server
uvicorn artpull.web:app --reload
```

Add an author in `/authors`, press fetch, then push works to monbooru from
`/works`.

`EUROPEANA_KEY` is optional; frame falls back to its shared demo key.

## Docker Compose

```
cp .env.example .env
# set MONBOORU_URL and MONBOORU_TOKEN (monbooru API token)
docker compose up -d
```

Open http://localhost:8000. Data lives in ./data and settings come from .env.

To build the image locally instead of pulling the published one, replace
`image:` with `build: .` in docker-compose.yml and run `docker compose up -d --build`.

Pushes build a Docker image on every push and publish it to GHCR under the
repository's packages.

## Sources

Frame's museum sources: Europeana, Wikimedia Commons, Openverse, The Met,
Art Institute of Chicago, Cleveland Museum of Art.
