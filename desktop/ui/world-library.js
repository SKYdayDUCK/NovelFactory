/* Author-created examples for the local design fixture only. */
const AtlasLibrary = (() => {
  const series = ["雾港正传", "北堤前传", "外海纪事"];
  const books = [
    {
      name: "雾港档案",
      series: [0],
      genres: ["悬疑", "规则怪谈"],
      chron: 2,
      pub: 1,
      read: 1,
      role: "正传",
      pin: "v3",
      branch: "主线",
    },
    {
      name: "灯塔旧历",
      series: [1],
      genres: ["奇幻", "悬疑"],
      chron: 1,
      pub: 2,
      read: 2,
      role: "前传",
      pin: "v2",
      branch: "北堤旧历",
    },
    {
      name: "逆潮来信",
      series: [0, 2],
      genres: ["悬疑", "航海冒险"],
      chron: 3,
      pub: 3,
      read: 3,
      role: "联动外传",
      pin: "v3",
      branch: "主线／外海异闻",
    },
  ];
  const entries = [
    {
      name: "双印通行规则",
      group: "制度与例外",
      version: "v3",
      scope: "宇宙通用 · 逐书采纳",
      text: "临时停航令需要港务印和领航印。发现只有一道印的信件时，记录员可以暂停登记，向领航员求证。",
      source: "K017",
      old: "临时停航令由港务处登记。",
    },
    {
      name: "北堤灯塔",
      group: "地理与设施",
      version: "v2",
      scope: "雾港及北堤水域",
      text: "旧港外堤上的值夜灯塔，连接门房和档案室。密信交接与回访分别发生在这两个地点。",
      source: "E041",
    },
    {
      name: "封港传言",
      group: "秘密与传闻",
      version: "v1",
      scope: "按角色视角披露",
      text: "值夜人以为港区即将停航。林岚查验原件后才知道传言缺少依据。",
      source: "K016",
    },
    {
      name: "潮汐密信",
      group: "器物与流转",
      version: "v1",
      scope: "主线 · 北堤灯塔",
      text: "阿澈递交的信件，暂由沈砚保管。保管人与作者分开记录。",
      source: "E039",
    },
  ];
  function shelf({ seriesId = "", genre = "", order = "read" } = {}) {
    return books
      .filter(
        (b) =>
          (seriesId === "" || b.series.includes(+seriesId)) &&
          (!genre || b.genres.includes(genre)),
      )
      .sort((a, b) => a[order] - b[order]);
  }
  return { series, books, entries, shelf };
})();
if (typeof module !== "undefined") module.exports = AtlasLibrary;
