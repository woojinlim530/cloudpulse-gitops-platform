.PHONY: up down test lint helm-lint tf-validate loadtest clean

up:
	docker compose up --build -d

down:
	docker compose down -v

test:
	python -m unittest discover -s services/gateway-api/tests -v
	python -m unittest discover -s services/worker/tests -v

lint:
	ruff check services/
	hadolint services/gateway-api/Dockerfile services/worker/Dockerfile

helm-lint:
	helm lint deploy/helm/cloudpulse -f deploy/helm/cloudpulse/values-dev.yaml
	helm lint deploy/helm/cloudpulse -f deploy/helm/cloudpulse/values-prod.yaml
	helm template cloudpulse deploy/helm/cloudpulse -f deploy/helm/cloudpulse/values-prod.yaml > /dev/null

tf-validate:
	terraform -chdir=infra/terraform/environments/dev fmt -check -recursive
	terraform -chdir=infra/terraform/environments/dev init -backend=false && terraform -chdir=infra/terraform/environments/dev validate
	terraform -chdir=infra/terraform/environments/prod init -backend=false && terraform -chdir=infra/terraform/environments/prod validate

loadtest:
	k6 run loadtest/k6-slo-test.js

clean:
	find . -type d -name "__pycache__" -exec rm -rf {} +
