const path = require('path');

module.exports = {
  paths: {
    appHtml: path.resolve(__dirname, 'src/index.html'),
  },
  webpack: {
    alias: {
      '@': path.resolve(__dirname, 'src'),
    },
  },
};
