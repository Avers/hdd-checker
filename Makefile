VERSION := $(shell cat VERSION 2>/dev/null || echo "0.0.0")

.PHONY: test version bump

test:
	python3 -m unittest discover -s tests -v

version:
	@echo $(VERSION)

bump:
	@if [ -z "$(part)" ]; then \
		echo "Usage: make bump part=patch|minor|major"; \
		exit 1; \
	fi; \
	v=$$(cat VERSION); \
	major=$$(echo $$v | cut -d. -f1); \
	minor=$$(echo $$v | cut -d. -f2); \
	patch=$$(echo $$v | cut -d. -f3); \
	if [ "$(part)" = "patch" ]; then \
		patch=$$((patch + 1)); \
	elif [ "$(part)" = "minor" ]; then \
		minor=$$((minor + 1)); \
		patch=0; \
	elif [ "$(part)" = "major" ]; then \
		major=$$((major + 1)); \
		minor=0; patch=0; \
	else \
		echo "Unknown part: $(part). Use patch, minor, or major"; \
		exit 1; \
	fi; \
	echo "$$major.$$minor.$$patch" > VERSION; \
	echo "Bumped to $$major.$$minor.$$patch"; \
	git tag -a "v$$major.$$minor.$$patch" -m "Release v$$major.$$minor.$$patch" 2>/dev/null && echo "Tag v$$major.$$minor.$$patch created" || echo "Could not create git tag"
