// Only use stable browser URLs here. Menu paths describe destinations that
// require navigation after login or depend on the active account.
const platforms = {
  douyin: {
    works: 'https://creator.douyin.com/creator-micro/content/manage',
    collections: 'https://creator.douyin.com/creator-micro/content/collection/manage',
    collectionMenu: '内容管理 → 合集管理',
  },
  kuaishou: {
    works: 'https://cp.kuaishou.com/article/manage/video',
    collections: 'https://cp.kuaishou.com/article/manage/collection',
  },
  bilibili: {
    works: 'https://member.bilibili.com/platform/upload-manager/article',
    collections: 'https://member.bilibili.com/platform/upload-manager/ep',
    noteCollections: 'https://member.bilibili.com/platform/upload-manager/opus',
    collectionMenu: '内容管理 → 合集管理',
  },
  xiaohongshu: {
    works: 'https://creator.xiaohongshu.com/new/note-manager',
  },
  tencent: {
    works: 'https://channels.weixin.qq.com/platform/post/list',
    collections: 'https://channels.weixin.qq.com/platform/post/list?tab=collection',
    collectionMenu: '内容管理 → 合集管理',
  },
  baijiahao: {
    works: 'https://baijiahao.baidu.com/builder/rc/home',
    worksMenu: '内容管理 → 作品管理',
    collections: 'https://baijiahao.baidu.com/builder/rc/home',
    collectionMenu: '内容管理 → 合集',
  },
  dayu: {
    works: 'https://mp.dayu.com/dashboard/index',
    worksMenu: '内容管理 → 我的作品',
  },
  alipay: {
    works: 'https://c.alipay.com/page/content-creation/posts',
  },
  weibo: {
    works: 'https://weibo.com/me',
    worksMenu: '个人主页 → 微博',
  },
  hupu: {
    works: 'https://www.hupu.com/',
    worksMenu: '我的首页 → 我的发帖',
  },
  tiktok: {
    works: 'https://www.tiktok.com/tiktokstudio/content',
  },
  xueqiu: {
    works: 'https://xueqiu.com/',
    worksMenu: '个人主页 → 专栏',
  },
  youtube: {
    works: 'https://www.youtube.com/my_videos',
    collections: 'https://studio.youtube.com/',
    collectionMenu: '内容 → 播放列表',
  },
  zhihu: {
    works: 'https://www.zhihu.com/creator/manage/creation',
  },
  wechat: {
    works: 'https://mp.weixin.qq.com/',
    worksMenu: '内容与互动 → 发表记录',
    collections: 'https://mp.weixin.qq.com/',
    collectionMenu: '内容与互动 → 合集标签',
    collectionKind: 'note',
  },
  facebook: {
    works: 'https://www.facebook.com/me',
    worksMenu: '个人主页 → 帖子',
  },
  'facebook-page': {
    works: 'https://business.facebook.com/latest/posts/published_posts',
  },
  instagram: {
    works: 'https://business.facebook.com/latest/posts/published_posts',
    worksMenu: '选择已连接的 Instagram 账号',
  },
}

export function platformWorks(platform) {
  return Object.hasOwn(platforms, platform) ? platforms[platform].works : undefined
}

export function platformWorksMenu(platform) {
  return Object.hasOwn(platforms, platform) ? platforms[platform].worksMenu : undefined
}

export function platformCollectionLink(platform, kind) {
  if (!Object.hasOwn(platforms, platform)) return
  const { collections, noteCollections, collectionMenu, collectionKind = 'video' } = platforms[platform]
  if (kind === 'note' && noteCollections) return { href: noteCollections, menu: collectionMenu }
  if (collections && kind === collectionKind) return { href: collections, menu: collectionMenu }
}
