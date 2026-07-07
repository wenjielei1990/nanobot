# Knowledge Store：Place / Address / Residence 建模

状态：草案
日期：2026-07-04
主题：地址要不要单独做 entity?多住所、搬家、一家人共享住址怎么建模?

---

## 1. 问题

现在的模型里,地址是 place 的属性:

```
person:p_dad --residence.place--> place:home
place:home . address.city = "Example City"
place:home . address.street = ...
```

几个真实场景让人怀疑这够不够:

1. **一个人有多处住所**:上海一套、美国一套。
2. **搬家**:美国这边从 Example City 搬到 Previous Example City。
3. **一家人共享一个住址**:爸爸妈妈孩子住同一个家。

由此冒出一个想法:**要不要把 address 抽成独立 entity**,变成
`person → place → address` 三层,这样是不是更灵活?

---

## 2. 结论(先给)

1. **address 不要单独做 entity**——对这个领域是过度规范化,收益极小、复杂度实打实增加。地址就是 place 的属性,保持现状。
2. **真正的问题不在 address,在两处**:
   - `residence.place` 的**基数**(一个人能不能有多处住所);
   - **place 的身份**(搬家到底是"同一个 place 地址变了",还是"换到另一个 place")。
3. **一家人共享一个 place 不是问题,是正确设计**,而且正好是"地址挂 place、不挂 person"的最好理由。

---

## 3. 为什么 address 不该做独立 entity

抽成 entity 的前提,是它**需要独立的身份**:要么被多个上级共享,要么要在它自己身上挂事实。address 两条都不满足:

- **place ↔ address 基本是 1:1**。极少出现"两个不同的 place 用同一个 address"。
- **没人需要给 address 本身挂事实**。address 就是 street/city/state/zip 几个字段,是 place 的描述,不是一个会被独立引用、独立演化的对象。
- 加一层 `person → place → address` 只是**多一跳间接**,查地址要多走一步,写地址要先建 address 实体——**为不存在的灵活性付真实的复杂度**。

一句话:**address 是 place 的"值",不是"物"。** 值就用属性,别升成实体。

> 反例检验:什么时候 address 才值得做实体?——如果你要做地址簿去重、把同一个物理地址的多个 place 归并、给地址挂地理编码/POI 元数据……那是地图/LBS 产品的方向。生活助理 V1 不是,别提前上。

---

## 4. 真正的问题一:一个人多处住所 → residence 的基数

这和 address 无关,是 **`residence.place` 边的基数问题**。

现状:`residence.place` 是 **single_edge**(一个人只能有一个 active 住所)。上海 + 美国两套 → 装不下。

**改法**:把 `residence.place` 变成 **multi_edge**,一个人可以连多个 place:

```
person:p_dad --residence.place--> place:cn_home   metadata.label = "上海"
person:p_dad --residence.place--> place:us_home   metadata.label = "美国的家"
```

再配一个"默认/主住所"的概念(天气、通勤这些默认取哪处):

- 方案 A:单独一个 `residence.primary`(**single_edge**)指向主住所;
- 方案 B:在某条 `residence.place` 边的 metadata 里标 `primary = true`。

推荐 **方案 A**——single_edge 天然保证"只有一个 primary"(靠 slot_key 唯一约束),不用应用层自己维护"只能有一个真"。

**注意:address-as-entity 解决不了这个问题**——就算 address 是实体,你还是有两个 place、两个地址,人还是要连两处。基数问题只能靠 residence 多值 + primary 解决。

---

## 5. 真正的问题二:搬家 → place 的身份

搬家有两种截然不同的建模,选错会丢历史、也不符合物理直觉。

### 错误做法:改旧 place 的地址

```
place:home . address.city = "Example City"  →  supersede 成 "Previous Example City"
```

这等于说"**同一个物理位置,地址变了**"——不符合直觉(物理位置的地址是不变的),而且把 `place:home` 当成一个"地址会漂移"的对象,丢了"你 2020 年住哪"的历史。

### 正确做法:换到一个新 place

搬家 = **物理位置变了 = 一个新 place(带新地址)+ 把 residence 边改指过去**:

```
# 旧的保留成历史
place:sc (address.city = Example City)   ← 还在,只是没人 residence 指它了
# 新建
place:pa (address.city = Previous Example City)
person:p_dad --residence.place--> place:pa   （旧的 --> place:sc 被 supersede)
```

好处:
- **place = 一个稳定的物理位置**,地址是它内在的、不变的属性;
- **搬家的历史天然保留**(旧 place 和旧 residence 边都在,status=superseded);
- "曾住 Example City"可查。

### 推论:"home / 家"是**角色**,不是固定实体

现在冷启动建了个 `place:home`,然后指望它的地址随搬家 supersede——这就是上面的"错误做法"。更对的理解:

> **"home / 家" 是一个角色 = 这个人当前的 primary residence place**,通过 residence 边动态解析,而不是一个地址会变的孤立实体。

- 用户说"我家在 X":意思是"我的主住所是一个位于 X 的 place"。首次 → 建一个 place(地址 X)+ residence.primary 边。
- 搬家 → 建新 place + primary 边改指。
- "家"每次解析到"当前 primary residence 指向的那个 place"。

---

## 6. 一家人共享 place —— 不是问题,是对的

多个 person 的 residence 边指向**同一个 place**:

```
person:p_dad --residence.place--> place:home
person:p_mom --residence.place--> place:home
person:p_son --residence.place--> place:home
place:home . address.city = "Example City"
```

这**完全正确**,而且是"地址挂 place、不挂 person"的最强理由:

- 地址**只存一份**(在 place 上),一家人共享;
- 搬家改一次 place / 换一次边,**全家自动生效**;
- 如果地址挂在 person 上,就得给每个人各写一遍、改地址要改三遍、还会不一致。

所以现状"address 绑到 place"在这一点上**恰恰是对的**,别动。

---

## 7. 对当前 V1 的影响 / 分阶段

| 维度 | 现状 | 建议 | 什么时候做 |
|---|---|---|---|
| address 存哪 | place 的属性 | **不变**(不做 address 实体) | — |
| 一家人共享 | 多 person → 同 place | **不变**(正确) | — |
| residence 基数 | single_edge | 改 **multi_edge** + 加 `residence.primary`(single_edge) | 想支持多住所时 |
| 搬家语义 | 倾向改旧 place 地址 | 改成**新 place + 改 residence 边** | 想保留搬家历史时 |
| "home/家" | 固定 `place:home`、地址会漂 | 理解成**primary residence 角色**,动态解析 | home-as-role 落地时 |

**V1 纵切片(单一住所、一家人共享一个 home)在现状模型下够用**——因为只有一处住所、不涉及搬家历史时,"place:home + 地址 supersede"退化成能用的近似。上面的改进是为**多住所 + 搬家历史**准备的,可以分阶段上,而且**都不需要 address 实体**:

- 近期低成本:`residence.place` 改 multi_edge、加 `residence.primary`(纯 predicate 表调整)。
- 中期:搬家走"新 place + 改边";resolver 里"home/家"解析到 primary residence,而不是固定 `place:home`。

---

## 8. 一句话总结

**address 是 place 的值,不升成实体;place 是稳定的物理位置,地址是它内在属性;residence 是 person→place 的边(应支持多值 + primary);搬家 = 新 place + 改边(保历史);"家"是角色不是固定节点;一家人共享一个 place 正确且必要。** 现在的模型方向对(地址挂 place),要补的是 residence 多值和搬家/home 的身份语义,而不是引入 address 实体。
