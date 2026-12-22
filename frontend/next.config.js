/** Proxies /api/* to the FastAPI backend so the browser never needs CORS. */
module.exports = { reactStrictMode: true, async rewrites() { return [{ source: "/api/:path*", destination: `${process.env.BACKEND_URL || "http://localhost:8000"}/api/:path*` }]; } };
