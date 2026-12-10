import eslint from "@eslint/js";
import jsdoc from "eslint-plugin-jsdoc";
import vue from "eslint-plugin-vue";
import globals from "globals";
import tseslint from "typescript-eslint";

const namedFunctionContexts = [
  "FunctionDeclaration",
  "MethodDefinition",
  "VariableDeclarator[id.type='Identifier'] > ArrowFunctionExpression",
  "VariableDeclarator[id.type='Identifier'] > FunctionExpression",
  "Property[key.type='Identifier'] > ArrowFunctionExpression",
  "Property[key.type='Identifier'] > FunctionExpression",
];

export default tseslint.config(
  {
    ignores: ["coverage/**", "dist/**", "src/api/schema.ts"],
  },
  eslint.configs.recommended,
  ...tseslint.configs.recommended,
  ...vue.configs["flat/recommended"],
  {
    files: ["**/*.{js,mjs}"],
    languageOptions: { globals: globals.node },
  },
  {
    files: ["scripts/**/*.mjs"],
    plugins: { jsdoc },
    rules: {
      "jsdoc/require-description": "error",
      "jsdoc/require-jsdoc": ["error", { contexts: namedFunctionContexts }],
    },
  },
  {
    files: ["**/*.{ts,vue}"],
    languageOptions: {
      globals: {
        ...globals.browser,
        ...globals.node,
      },
      parserOptions: {
        parser: tseslint.parser,
        extraFileExtensions: [".vue"],
      },
    },
    plugins: { jsdoc },
    rules: {
      "jsdoc/check-alignment": "error",
      "jsdoc/check-indentation": "error",
      "jsdoc/require-description": "error",
      "jsdoc/require-jsdoc": ["error", { contexts: namedFunctionContexts }],
      // The project intentionally keeps compact, readable templates; semantic Vue rules remain enabled.
      "vue/attributes-order": "off",
      "vue/first-attribute-linebreak": "off",
      "vue/html-closing-bracket-newline": "off",
      "vue/html-self-closing": "off",
      "vue/max-attributes-per-line": "off",
      "vue/multi-word-component-names": "off",
      "vue/singleline-html-element-content-newline": "off",
    },
  },
  {
    files: ["tests/**/*.ts", "vite.config.ts", "playwright.config.ts"],
    rules: {
      "jsdoc/require-description": "off",
      "jsdoc/require-jsdoc": "off",
      "vue/one-component-per-file": "off",
    },
  },
);
