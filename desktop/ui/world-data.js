/* Synthetic author-workspace snapshot. The browser and the offline MCP reader load the same objects. */
const AtlasData = (() => {
  const snapshot = "mist-harbor/main/world-042/manuscript-03";
  const kinds = ["人物", "道具", "势力", "传闻", "设定", "地点"];
  const relations = ["持有", "隶属", "传播", "约束", "位于", "关联"];
  const people = ["林岚", "沈砚", "阿澈"];
  const raw = [
    ["林岚", 0, "港务记录员，调查停航令的来源。"],
    ["沈砚", 0, "负责换班的值夜领航员。"],
    ["阿澈", 0, "替旧港灯塔递信的信使。"],
    ["潮汐密信", 1, "带有两次不同落款的手写信。"],
    ["旧港议会", 2, "保管港区规章的议事机构。"],
    ["封港传言", 3, "有人声称今晚所有船只都必须停航。"],
    ["双印通行规则", 4, "临时停航令须由港务与领航双方盖印。"],
    ["北堤灯塔", 5, "旧港外堤的交接点。"],
    ["紫印钥匙", 1, "灯室档案柜的钥匙。"],
    ["夜航队", 2, "负责夜航引导的船队。"],
    ["第二封信", 3, "被提及、尚未核实的一封回信。"],
    ["逆潮窗口", 4, "两次涨潮之间的通航时段。"],
  ];
  const events = [
    [
      "E038",
      22,
      0,
      0,
      "进入北堤",
      "林岚登记进入北堤灯塔。",
      7,
      0,
      "门簿上，第一个名字是林岚。",
    ],
    [
      "E039",
      68,
      2,
      0,
      "递交密信",
      "阿澈把潮汐密信交给沈砚。",
      3,
      0,
      "阿澈把封好的信按在沈砚掌心。",
    ],
    [
      "K016",
      94,
      1,
      1,
      "误信封港",
      "沈砚听到封港传言，此时尚未见到正式通告。",
      5,
      0,
      "他把传言记作了指令。",
    ],
    [
      "E040",
      138,
      0,
      0,
      "核验双印",
      "林岚取出规章，比对密信上的印章。",
      6,
      1,
      "纸上只留下一枚港务印。",
    ],
    [
      "K017",
      158,
      0,
      1,
      "识破传言",
      "林岚从双印规则推知密信不能作为停航令。",
      6,
      1,
      "还缺一道印，她合上规章。",
    ],
    [
      "D012",
      190,
      0,
      2,
      "披露缺印",
      "正文第一次向读者展示缺失的领航印。",
      3,
      1,
      "灯光移过空白的第二个印位。",
    ],
    [
      "E041",
      237,
      1,
      0,
      "回访灯塔",
      "沈砚返回灯塔请林岚核实传言。",
      7,
      2,
      "沈砚回到灯下，指向门簿的签名。",
    ],
    [
      "K018",
      263,
      1,
      1,
      "更正认知",
      "沈砚看到原件，撤回对停航传言的判断。",
      5,
      2,
      "他划去了值班册上的停航二字。",
    ],
    [
      "E042",
      304,
      2,
      0,
      "归还钥匙",
      "阿澈把紫印钥匙交回档案柜。",
      8,
      2,
      "钥匙在锁孔里转了半圈。",
    ],
    [
      "D013",
      330,
      1,
      2,
      "交代更正",
      "读者从更正后的值班册得知传言失实。",
      5,
      2,
      "值班册的旁注写着：照常引航。",
    ],
  ].map(
    (
      [id, t, actor, lane, title, summary, subject, chapter, quote],
      i,
      rows,
    ) => ({
      id,
      t,
      actor,
      lane,
      title,
      summary,
      subject,
      chapter,
      quote,
      participants:
        lane === 2
          ? []
          : id === "E039"
            ? [2, 1]
            : id === "E041"
              ? [1, 0]
              : [actor],
      anchor:
        "S" +
        (chapter + 4) +
        "." +
        (i + 1 - rows.findIndex((row) => row[7] === chapter)),
    }),
  );
  const nodes = raw.map(([name, kind, note], id) => ({ id, name, kind, note }));
  const edges = [];
  const edge = (a, b, kind, source = null) =>
    edges.push({ a, b, kind, source });
  [
    [0, 4, 1, null],
    [2, 3, 0, 1],
    [1, 5, 5, 2],
    [6, 3, 3, 3],
    [0, 6, 5, 4],
    [3, 7, 4, null],
    [1, 7, 4, 6],
    [1, 5, 5, 7],
    [2, 8, 0, 8],
    [1, 9, 1, null],
    [10, 3, 5, null],
    [11, 7, 3, null],
  ].forEach((args) => edge(...args));
  const districts = [
    "北堤",
    "雾桥",
    "星浦",
    "旧港",
    "西岬",
    "潮门",
    "灯湾",
    "南屿",
    "月港",
    "霜湾",
    "岩岬",
    "鸣沙",
  ];
  const names = [
    ["守灯人", "抄录员", "领航员"],
    ["铜罗盘", "潮位簿", "航图"],
    ["巡检所", "引航会", "邮务站"],
    ["失踪航次", "回声传言", "灯影异闻"],
    ["换班约定", "停航条例", "航线章程"],
    ["观潮台", "泊位", "灯室"],
  ];
  districts.forEach((district, c) =>
    names.forEach((list, kind) =>
      list.forEach((suffix, i) => {
        const id = nodes.length;
        nodes.push({
          id,
          name: district + suffix,
          kind,
          note: district + "档案中的" + kinds[kind] + "条目。",
          cluster: c,
        });
        const root = [0, 3, 4, 5, 6, 7][kind];
        edge(id, root, [5, 5, 1, 2, 3, 4][kind]);
        if (i > 0) edge(id, id - 1, 5);
        if (kind > 0) edge(id, id - 3, [5, 0, 1, 2, 3, 4][kind]);
      }),
    ),
  );
  const lanes = ["角色行动", "角色认知", "读者披露"];
  const chapters = [
    "第 04 章 · 交接记录",
    "第 05 章 · 潮汐时刻",
    "第 06 章 · 回港之后",
  ];
  const versions = [
    ["v02", "v03", "密信被放在灯下。", "阿澈把封好的信按在沈砚掌心。"],
    ["v01", "v02", "信上盖着港务印。", "灯光移过空白的第二个印位。"],
    ["v02", "v03", "他在值班册上签了名。", "他划去了值班册上的停航二字。"],
  ];
  const time = (t) => {
    const n = 480 + Math.round(t);
    return (
      (n < 0 ? "−" : "") +
      String(Math.floor(Math.abs(n) / 60)).padStart(2, "0") +
      ":" +
      String(Math.abs(n) % 60).padStart(2, "0")
    );
  };
  function timeline({ actor = null, from = 0, to = 360, lane = null } = {}) {
    return events.filter(
      (e) =>
        (actor === null || e.participants.includes(actor)) &&
        e.t >= from &&
        e.t <= to &&
        (lane === null || e.lane === lane),
    );
  }
  let graphKey, graphValue;
  function graph({
    types = [0, 1, 2, 3, 4, 5],
    links = [0, 1, 2, 3, 4, 5],
    point = null,
  } = {}) {
    const key = JSON.stringify([types, links, point?.tick]);
    if (key === graphKey) return graphValue;
    const visible = nodes.filter((n) => types.includes(n.kind)),
      ids = new Set(visible.map((n) => n.id));
    const connections = edges.filter((e) => links.includes(e.kind) && ids.has(e.a) && ids.has(e.b) &&
      (!point || e.source == null || events[e.source].t <= point.tick));
    graphKey = key;
    graphValue = { nodes: visible, edges: connections };
    return graphValue;
  }
  function evidence(id) {
    const e = events.find((e) => e.id === id);
    return e
      ? {
          ...e,
          snapshot,
          chapterTitle: chapters[e.chapter],
          version: versions[e.chapter][1],
        }
      : null;
  }
  function related(id) {
    return events.filter(
      (e) => e.subject === id || e.participants.includes(id),
    );
  }
  return {
    snapshot,
    kinds,
    relations,
    people,
    nodes,
    edges,
    events,
    lanes,
    chapters,
    versions,
    time,
    timeline,
    graph,
    evidence,
    related,
  };
})();
if (typeof module !== "undefined") module.exports = AtlasData;
