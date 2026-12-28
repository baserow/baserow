import path from 'path'

export const routes = [
  {
    name: 'docs-page',
    path: '/docs/:docsId/page/:pageId',
    file: path.resolve(__dirname, 'pages/docsPage.vue'),
  },
]
