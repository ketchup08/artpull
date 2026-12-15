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
`/works`. Each author has a collection; it is sent to monbooru as the image's
home collection (`collection` on the API), so artists can land in different
galleries. If an author's collection is empty, `MONBOORU_DEFAULT_COLLECTION`
is used. An author's fetch interval, auto push and collection can be changed
later from the authors list (fields left out of an update, or an empty
interval, keep their stored values).

A background scheduler checks every 10 minutes and fetches each author whose
own interval (in hours) has passed since their last fetch.
`FETCH_INTERVAL_HOURS` is the interval new authors get when none is given.
With auto push enabled, fetching (manual or scheduled) also pushes the
author's unpushed works; tags are stored when works are fetched and again when
they are pushed.

Tags use monbooru's tag forms. The artist is sent in the artist category as
`artist:<Name>`, with spaces turned into underscores (`Claude Monet` becomes
`artist:Claude_Monet`); a name already starting with `artist:` is not
prefixed again. Colour tags from frame are sent as bare names, so they land
in monbooru's general category.

`FETCH_INTERVAL_HOURS` and `MAX_PER_SOURCE` must be whole numbers of at least
1; the app refuses to start otherwise.

`EUROPEANA_KEY` is optional; frame falls back to its shared demo key.

## Automatic random intake

Besides the authors you add, artpull draws random paintings from the
museums on its own, the way frame's discovery draws do; no author is needed.
By default it adds **1 painting every 24 hours** and pushes it to monbooru,
into `RANDOM_COLLECTION` or, when that is empty, `MONBOORU_DEFAULT_COLLECTION`.
The first draw happens at the scheduler's first check, within 10 minutes of
start.

Each run tries the sources in random order and asks each for random
paintings. Works already stored (by any author), works without a thumbnail
and works frame does not count as paintings (a museum's "painting" category
can let ceramics or textiles through) are skipped. A source that fails or has
nothing new is skipped too, and the next is tried until `RANDOM_COUNT` new
works are found. Expect some sources to give nothing: the Art Institute of
Chicago can be behind a bot wall, and Europeana and Wikimedia Commons often
return few or no random paintings; The Met, Cleveland and Openverse are the
usual providers. A run that finds fewer than `RANDOM_COUNT` new works just
logs it and tries again at the next interval.

The works are filed under an internal author named `Random (automatic)`, so
on `/works` you can filter by it to see or push them, and deleting that author
removes them (it is created again at the next run while the intake is
enabled). They are tagged like every other work: `artist:<Name>` from the
museum's record plus frame's colour tags. With auto push on, each run also
pushes any earlier random works that are not in monbooru yet. That author's
collection, auto push and interval follow the settings below and are reset to
them at each run, so change them through the environment rather than on the
authors page. Its "fetch" button draws at random as well.

| Variable | Default | Meaning |
| --- | --- | --- |
| `RANDOM_ENABLED` | `true` | `false` turns the intake off |
| `RANDOM_INTERVAL_HOURS` | `24` | hours between runs (at least 1) |
| `RANDOM_COUNT` | `1` | new paintings per run (at least 1) |
| `RANDOM_COLLECTION` | empty | monbooru collection; empty uses `MONBOORU_DEFAULT_COLLECTION` |
| `RANDOM_AUTO_PUSH` | `true` | `false` stores the works without pushing them |

Booleans accept `true/false`, `yes/no`, `on/off` and `1/0`; an invalid value
or a number below 1 stops the app at start.

## Docker Compose

Save this as `docker-compose.yml` — no repo clone needed:

```
services:
  artpull:
    image: ghcr.io/ketchup08/artpull:latest
    ports:
      - "8000:8000"
    environment:
      DATA_DIR: /data
      MONBOORU_URL: http://localhost:8455
      MONBOORU_TOKEN: ""
      MONBOORU_DEFAULT_COLLECTION: ""
      EUROPEANA_KEY: ""
      FETCH_INTERVAL_HOURS: "24"
      MAX_PER_SOURCE: "10"
      RANDOM_ENABLED: "true"
      RANDOM_INTERVAL_HOURS: "24"
      RANDOM_COUNT: "1"
      RANDOM_COLLECTION: ""
      RANDOM_AUTO_PUSH: "true"
    volumes:
      - ./data:/data
    restart: unless-stopped
```

Set `MONBOORU_URL` and `MONBOORU_TOKEN` to your monbooru, then:

```
docker compose up -d
```

Open http://localhost:8000. Data lives in ./data. To build from source instead
of the published image, replace `image:` with `build: .` and run
`docker compose up -d --build`.

Pushes build a Docker image on every push and publish it to GHCR under the
repository's packages.

## Sources

Frame's museum sources: Europeana, Wikimedia Commons, Openverse, The Met,
Art Institute of Chicago, Cleveland Museum of Art.
