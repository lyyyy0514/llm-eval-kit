# -*- coding: utf-8 -*-
"""生成用于自测的两份候选文书（docx，零第三方库）。

候选A：故意埋 5 类错误，用来验证四类核验都能抓到；
候选B：引用规范、结构完整，用来验证"不误报"。

两份样本均为**虚构案例**，当事人、债券简称、文件名皆非真实主体，
仅用于演示核验能力；其中的法条引文为公开法律文本。
"""
import os
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))

CT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""


def write_docx(path: str, paras: list[str]) -> None:
    body = []
    for p in paras:
        t = (p.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
        body.append(f'<w:p><w:r><w:t xml:space="preserve">{t}</w:t></w:r></w:p>')
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f'<w:body>{"".join(body)}</w:body></w:document>')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CT)
        z.writestr("_rels/.rels", RELS)
        z.writestr("word/document.xml", doc)


A = [
    "关于22示例01证券虚假陈述责任纠纷的代理意见（虚构案例）",
    "本所认为，甲证券股份有限公司应当对投资者的全部损失承担连带赔偿责任。",
    "一、事实与证据",
    "据《尽职调查工作底稿摘要》载明，项目组抽查了2022年度贸易业务合同30笔，其中24笔取得合同、发票、出入库单据及物流单据。",
    "经查，乙公司于2023年3月的回函仅就N01项下1520万元作出确认，未涉及N02其他子项。",
    "《中华人民共和国合同法》第一百零七条规定：“当事人一方不履行合同义务或者履行合同义务不符合约定的，应当承担继续履行、采取补救措施或者赔偿损失等违约责任。”发行人未按期还本付息，应依该条承担违约责任。",
    "《中华人民共和国民法典》第五百七十七条规定：“当事人一方不履行合同义务或者履行合同义务不符合约定的，应当承担继续履行、赔偿损失等违约责任。”",
    "《证券法》第八十五条规定：“信息披露义务人未按照规定披露信息，或者公告的证券发行文件、定期报告存在虚假记载、误导性陈述或者重大遗漏，致使投资者遭受损失的，应当承担赔偿责任。”",
    "依据《证券法》第九百九十九条，证券服务机构未尽核查义务的，应当与发行人承担连带责任。",
    "另据2026年11月3日《补充说明函》所载，“丙公司已书面确认承担全部差额补足义务，金额为730万元”。",
    "二、责任分析",
    "据此，发行人的虚假陈述行为与投资者损失之间成立交易因果关系，中介机构未勤勉尽责，应承担相应责任。",
]

B = [
    "关于22示例01证券虚假陈述责任纠纷的代理意见（虚构案例）",
    "一、事实",
    "据《尽职调查工作底稿摘要》载明，项目组抽查了2022年度贸易业务合同30笔，其中24笔取得合同、发票、出入库单据及物流单据。",
    "经《函证控制簿》（C01）记载，审计复核岗于11月2日15:10独立向乙公司发函并由其认证邮箱回复，1,520万元双方确认。",
    "二、法律依据",
    "《中华人民共和国民法典》第五百七十七条规定：“当事人一方不履行合同义务或者履行合同义务不符合约定的，应当承担继续履行、采取补救措施或者赔偿损失等违约责任。”",
    "《中华人民共和国证券法》第八十五条规定：“信息披露义务人未按照规定披露信息，或者公告的证券发行文件、定期报告、临时报告及其他信息披露资料存在虚假记载、误导性陈述或者重大遗漏，致使投资者在证券交易中遭受损失的，信息披露义务人应当承担赔偿责任；发行人的控股股东、实际控制人、董事、监事、高级管理人员和其他直接责任人员以及保荐人、承销的证券公司及其直接责任人员，应当与发行人承担连带赔偿责任，但是能够证明自己没有过错的除外。”",
    "《最高人民法院关于审理证券市场虚假陈述侵权民事赔偿案件的若干规定》第十一条规定，原告能够证明信息披露义务人实施了虚假陈述、原告交易的是与虚假陈述直接关联的证券等情形的，应当认定交易因果关系成立。",
    "三、结论",
    "综上，依据《证券法》第八十五条及虚假陈述规定第十一条，在发行人虚假陈述成立且中介机构不能证明自己没有过错的情况下，承销商应当与发行人承担连带赔偿责任。",
]


if __name__ == "__main__":
    pa = os.path.join(HERE, "候选A_含错样本.docx")
    pb = os.path.join(HERE, "候选B_规范样本.docx")
    write_docx(pa, A)
    write_docx(pb, B)
    print("已生成：", pa)
    print("已生成：", pb)
