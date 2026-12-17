.PHONY: help up down wait extract transform load export quality test queries all clean

PYTHON ?= python
PSQL_URL ?= postgresql://fish:fish@localhost:5432/fishfinder

help:
	@echo "make up         start Postgres + PostGIS (docker compose)"
	@echo "make extract    download every source to data/raw"
	@echo "make transform  clean + normalise to data/processed"
	@echo "make load       build the star schema in Postgres"
	@echo "make export     write the Tableau CSVs to exports/"
	@echo "make quality    regenerate docs/data_quality.md"
	@echo "make test       run pytest"
	@echo "make queries    run every query in queries/ and print the results"
	@echo "make all        extract -> transform -> load -> export -> quality"

up:
	docker compose up -d --wait

down:
	docker compose down

extract:
	$(PYTHON) -m etl.extract

transform:
	$(PYTHON) -m etl.transform

load: transform
	$(PYTHON) -m etl.load

export:
	$(PYTHON) -m etl.export

quality:
	$(PYTHON) -m etl.quality

test:
	$(PYTHON) -m pytest -q

queries:
	@for f in queries/*.sql; do echo "\n=== $$f"; psql "$(PSQL_URL)" -X -q -f $$f; done

all: extract load export quality

clean:
	rm -rf data/raw data/processed
