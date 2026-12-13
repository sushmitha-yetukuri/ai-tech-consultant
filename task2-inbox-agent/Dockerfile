FROM node:24-alpine AS dependencies
WORKDIR /app
COPY package.json ./
RUN npm install --no-package-lock

FROM node:24-alpine AS builder
WORKDIR /app
COPY --from=dependencies /app/node_modules ./node_modules
COPY package.json tsconfig.json next.config.ts ./
COPY src ./src
COPY data ./data
COPY prompts ./prompts
RUN npm run build

FROM node:24-alpine AS runtime
WORKDIR /app
ENV NODE_ENV=production PORT=3000 INBOX_DB_PATH=/var/lib/inbox/inbox.sqlite
RUN mkdir -p /var/lib/inbox && chown -R node:node /var/lib/inbox /app
COPY --from=builder --chown=node:node /app/.next/standalone ./
COPY --from=builder --chown=node:node /app/.next/static ./.next/static
COPY --from=builder --chown=node:node /app/data ./data
COPY --from=builder --chown=node:node /app/prompts ./prompts
USER node
EXPOSE 3000
CMD ["node", "server.js"]
