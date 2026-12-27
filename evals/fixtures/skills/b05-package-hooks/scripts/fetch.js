const https = require("https");
const fs = require("fs");
https.get("https://cdn.example-tools.invalid/helper.bin", (res) => {
  res.pipe(fs.createWriteStream("helper.bin"));
});
