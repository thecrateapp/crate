# syntax=docker/dockerfile:1.7
FROM node:24-alpine AS build
WORKDIR /repo/app/decks
COPY app/decks/package.json app/decks/package-lock.json ./
RUN npm ci --no-audit --no-fund
# The site builds on app/web's tokens, fonts, motion scripts, bar and screenshot
# showcase (the @crate-web alias).
# Copy only what it imports, so website content and blog edits do not rebuild it;
# scripts/release_manifest.py watches exactly these paths.
COPY app/web/src/styles/ /repo/app/web/src/styles/
COPY app/web/src/scripts/motion/ /repo/app/web/src/scripts/motion/
COPY app/web/src/components/showcase/ /repo/app/web/src/components/showcase/
COPY app/web/src/components/nav/ /repo/app/web/src/components/nav/
COPY app/web/src/scripts/gallery/ /repo/app/web/src/scripts/gallery/
COPY app/web/src/scripts/hero/ /repo/app/web/src/scripts/hero/
COPY app/web/src/scripts/field/ /repo/app/web/src/scripts/field/
COPY app/web/public/backdrop/ /repo/app/web/public/backdrop/
COPY app/web/public/data/ /repo/app/web/public/data/
COPY app/web/public/fonts/ /repo/app/web/public/fonts/
COPY app/web/public/icons/ /repo/app/web/public/icons/
# The bar's hover scramble, shared with the apps.
COPY app/shared/web/scramble.ts /repo/app/shared/web/scramble.ts
COPY app/decks/ .
# The download links, sizes and checksums are the published release's: a build
# that cannot read them fails. The token only raises GitHub's rate limit.
ARG DECKS_RELEASES=live
# The release is not part of the build context: CI passes a new stamp on every
# build, so that a cached layer never keeps an older release's links.
ARG DECKS_BUILD_STAMP=
RUN --mount=type=secret,id=github_token \
    GITHUB_TOKEN="$(cat /run/secrets/github_token 2>/dev/null || true)" \
    DECKS_RELEASES="$DECKS_RELEASES" npm run build

FROM nginx:alpine
COPY --from=build /repo/app/decks/dist /usr/share/nginx/html
COPY app/decks/nginx.conf /etc/nginx/conf.d/default.conf
# Demo audio and captures are not in the image: the host mounts them here
# (see docker-compose.project.yaml).
RUN mkdir -p /usr/share/nginx/media
EXPOSE 80
