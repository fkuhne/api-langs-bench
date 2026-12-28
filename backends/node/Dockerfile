# The Node.js backend's image, in stages (spec/decisions/0037):
#   base     Node.js, and the production dependencies
#   dev      every dependency, for `docker compose run --rm node-checks`
#   build    the TypeScript compiled to JavaScript
#   runtime  the JavaScript and the production dependencies, run as a non-root user: what
#            `docker compose up` starts

FROM node:26.15.1-trixie-slim AS base
WORKDIR /app
COPY package.json package-lock.json ./

FROM base AS dev
RUN npm ci
# The contract, from Compose's named build context (spec/decisions/0011). The checks also mount
# it read-only at the same place, so they see the current file.
COPY --from=contract . /contract/
COPY . .

FROM dev AS build
RUN npm run build

FROM base AS runtime
# As Node.js's and Express's production guides ask
# (nodejs.org/en/learn/getting-started/nodejs-the-difference-between-development-and-production).
ENV NODE_ENV=production
RUN npm ci --omit=dev && npm cache clean --force
# The fake's tokens, from Compose's named build context (spec/decisions/0011).
COPY --from=contract fake-tokens.json /contract/fake-tokens.json
COPY --from=build /app/dist dist
USER node
EXPOSE 8000
# One process, for one CPU of the container's limit (spec/decisions/0027). It's node itself, not
# npm, so it gets Docker's signals, as the image's best practices ask.
ENTRYPOINT ["node", "dist/main.js"]
