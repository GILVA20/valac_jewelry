// CSS del panel de Contenido (/admin/contenido). Mismos tokens visuales que valacjoyas.com.
// Compilar: npm run build-css-estudio  → valac_estudio/web/static/estudio.css (se commitea, Heroku no corre Node).
module.exports = {
  content: ["./valac_estudio/web/templates/**/*.html"],
  theme: {
    extend: {
      colors: {
        noche: "#1f2937",
        hueso: "#faf8f4",
        oro: { DEFAULT: "#D4AF37", oscuro: "#8a6a10" },
      },
      fontFamily: {
        serif: ['"Playfair Display"', "serif"],
        sans: ["Inter", "system-ui", "sans-serif"],
      },
    },
  },
  plugins: [],
};
