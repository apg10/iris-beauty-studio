const jestPreset = require("jest-expo/jest-preset");

/** @type {import("jest").Config} **/
module.exports = {
  ...jestPreset,
  setupFilesAfterEnv: ["<rootDir>/jest.setup.js"],
  transformIgnorePatterns: [
    "node_modules/(?!(?:react-native|@react-native(-community)?|expo(n?)/?)*|ol|ol-mapbox-style|ol-mapbox-style-picker)/",
  ],
};
