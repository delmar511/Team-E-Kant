# -*- coding: utf-8 -*-
"""가상의 한국 PC/노트북 카탈로그 1,000건 결정적 생성기 (seed 고정).

같은 라인업(베이스 모델명, 예: ZEN-G15) 안에서 CPU·GPU·RAM 만 다른 파생 모델이 여럿 생기도록 만든다.
모델코드 형식: {브랜드}-{시리즈}-{CPU}-{GPU}-{RAM}G  예) ZEN-G15-R7-4060-16G
"""
from __future__ import annotations

import itertools
import random

TOTAL = 1000
SEED = 20261201

BRANDS = [
    ("ZEN", "제니스"), ("AST", "아스트라"), ("NVT", "노바텍"),
    ("HBC", "한빛컴"), ("AUR", "오로라"), ("PXO", "픽셀온"),
]

# CPU: 코드 -> (표시명, 성능 점수, 가격 가산)
CPUS = {
    "I5": ("인텔 코어 i5-14500H", 1, 0), "I7": ("인텔 코어 i7-14700H", 2, 250_000),
    "I9": ("인텔 코어 i9-14900HX", 3, 600_000), "R5": ("AMD 라이젠5 8645HS", 1, 0),
    "R7": ("AMD 라이젠7 8845HS", 2, 220_000), "R9": ("AMD 라이젠9 8945HX", 3, 550_000),
    "U5": ("인텔 코어 울트라5 225U", 1, 0), "U7": ("인텔 코어 울트라7 255U", 2, 230_000),
    "M4": ("ARM 옥타코어 M4급", 2, 0),
}
GPUS = {
    "IG": ("내장 그래픽", 0, 0), "4050": ("RTX 4050", 1, 300_000),
    "4060": ("RTX 4060", 2, 500_000), "4070": ("RTX 4070", 3, 900_000),
    "4080": ("RTX 4080", 4, 1_600_000),
}
RAM_PRICE = {8: -100_000, 16: 0, 32: 250_000, 64: 650_000}

# (시리즈 코드, 카테고리, 라인업 이름, 기본가, CPU 후보, GPU 후보, RAM 후보, 화면, 무게, 저장장치, 특징)
SERIES = [
    ("G15", "게이밍노트북", "G15 게이밍", 1_390_000, ["I7", "R7", "I9"], ["4050", "4060", "4070"], [16, 32], 15.6, 2.3, 1024,
     "165Hz 고주사율 디스플레이와 듀얼 팬 쿨링을 갖춘 게이밍 노트북"),
    ("G17", "게이밍노트북", "G17 프로 게이밍", 1_890_000, ["I9", "R9"], ["4070", "4080"], [32, 64], 17.3, 2.9, 2048,
     "240Hz QHD 대화면과 베이퍼 챔버 냉각으로 고사양 게임과 3D 작업에 대응하는 플래그십 게이밍 노트북"),
    ("A14", "노트북", "A14 에어", 890_000, ["U5", "U7"], ["IG"], [8, 16, 32], 14.0, 1.1, 512,
     "1.1kg 초경량 알루미늄 바디와 최대 20시간 배터리를 갖춘 휴대용 사무 노트북"),
    ("P16", "노트북", "P16 크리에이터", 1_590_000, ["I7", "R7", "I9"], ["IG", "4050", "4060"], [16, 32], 16.0, 1.9, 1024,
     "DCI-P3 100% OLED 디스플레이로 영상 편집과 디자인 작업에 적합한 크리에이터 노트북"),
    ("D7", "데스크탑", "D7 타워", 1_090_000, ["I5", "I7", "R7"], ["IG", "4060", "4070"], [16, 32], 0.0, 8.5, 1024,
     "확장 슬롯이 넉넉한 미들 타워 데스크탑으로 업그레이드가 쉬운 PC"),
    ("M1", "미니PC", "M1 미니", 590_000, ["U5", "U7", "R5"], ["IG"], [16, 32], 0.0, 0.6, 512,
     "손바닥 크기의 저전력 미니PC로 사무실과 홈서버 용도에 적합"),
    ("T11", "태블릿", "T11 탭", 690_000, ["M4"], ["IG"], [8, 16], 11.0, 0.5, 256,
     "펜 입력을 지원하는 11형 태블릿으로 필기와 콘텐츠 감상에 적합"),
]

REVIEW_TEMPLATES = {
    "게이밍노트북": ["배그 옵션 높음에서 프레임이 안정적이에요", "발열은 있지만 쿨링 모드 켜면 괜찮아요",
                 "팬 소음이 조금 큰 편", "가성비 게이밍 노트북으로 만족", "어댑터가 무거워서 휴대는 아쉬움"],
    "노트북": ["가벼워서 출퇴근용으로 최고", "배터리가 하루 종일 가요", "키감이 좋고 화면이 선명합니다",
             "영상 편집할 때 색감이 정확해요", "포트가 부족해서 허브가 필요해요"],
    "데스크탑": ["조립 품질이 깔끔합니다", "작업 속도가 빨라졌어요", "케이스 공간이 넓어 업그레이드 쉬움",
              "조용해서 사무실에서 쓰기 좋아요", "그래픽 작업도 무난합니다"],
    "미니PC": ["책상이 넓어졌어요", "사무용으로 충분한 성능", "전기세 부담이 적어요",
             "홈서버로 24시간 돌리는 중", "모니터 뒤에 달아서 깔끔"],
    "태블릿": ["필기감이 좋아요", "동영상 보기 좋은 화면", "가벼워서 들고 다니기 편함",
             "학교 수업용으로 만족", "배터리가 오래가요"],
}


def generate_products(total: int = TOTAL, seed: int = SEED) -> list[dict]:
    rng = random.Random(seed)
    products: list[dict] = []
    # 브랜드 x 시리즈 x (CPU x GPU x RAM) 조합을 라운드로빈으로 돌려 1,000건을 채운다
    lineups = [(b, s) for b in BRANDS for s in SERIES]
    variant_lists = []
    for (bcode, bname), s in lineups:
        series, category, lname, base_price, cpus, gpus, rams, display, weight, storage, feature = s
        # 브랜드별로 인텔/AMD 성향을 섞는다
        variants = list(itertools.product(cpus, gpus, rams))
        variant_lists.append(((bcode, bname), s, variants))

    generation = 0
    while len(products) < total:
        generation += 1
        added = False
        for (bcode, bname), s, variants in variant_lists:
            for cpu, gpu, ram in variants:
                if len(products) >= total:
                    break
                series, category, lname, base_price, *_ = s
                products.append(_make_product(rng, len(products) + 1, bcode, bname, s, cpu, gpu, ram, generation))
                added = True
        if not added:  # pragma: no cover
            break
    return products


def _make_product(rng, idx, bcode, bname, s, cpu, gpu, ram, generation) -> dict:
    series, category, lname, base_price, _c, _g, _r, display, weight, storage, feature = s
    cpu_name, cpu_tier, cpu_add = CPUS[cpu]
    gpu_name, gpu_tier, gpu_add = GPUS[gpu]
    year = 2026 - (generation - 1)
    gen_suffix = "" if generation == 1 else f"V{generation}"
    series_code = f"{series}{gen_suffix}"
    base_model = f"{bcode}-{series_code}"
    model_code = f"{base_model}-{cpu}-{gpu}-{ram}G"
    noise = rng.randint(-8, 8) * 10_000
    price = max(290_000, base_price + cpu_add + gpu_add + RAM_PRICE[ram] + noise - (generation - 1) * 150_000)
    weight_kg = round(weight + (0.1 if gpu_tier >= 3 else 0) + rng.choice([-0.05, 0, 0.05]), 2)
    rating = round(min(5.0, max(3.2, rng.gauss(4.3, 0.3))), 1)
    review_count = rng.randint(3, 2400)
    gpu_label = "내장 그래픽" if gpu == "IG" else f"NVIDIA {gpu_name}"
    name = f"{bname} {lname} {base_model} ({cpu}/{'내장' if gpu == 'IG' else gpu_name}/{ram}GB)"
    reviews = rng.sample(REVIEW_TEMPLATES[category], 2)
    display_txt = f"{display}형 디스플레이, " if display else ""
    description = (
        f"{bname}의 {year}년형 {lname} 라인업 제품입니다. {feature}입니다. "
        f"{cpu_name} 프로세서와 {gpu_label}, {ram}GB 메모리, {storage}GB NVMe SSD를 탑재했습니다. "
        f"{display_txt}무게 {weight_kg}kg. 이 제품은 다양한 사용 환경을 고려해 설계되었으며 "
        f"제조사 2년 무상 A/S와 전국 서비스센터 지원을 제공합니다. 구성품: 본체, 전원 어댑터, 설명서."
    )
    return {
        "product_id": f"P{idx:04d}",
        "name": name,
        "brand": bname,
        "category": category,
        "model_code": model_code,
        "base_model": base_model,
        "price": int(price),
        "cpu": cpu_name,
        "gpu": gpu_label,
        "ram_gb": ram,
        "storage_gb": storage,
        "display_inch": display,
        "weight_kg": weight_kg,
        "release_year": year,
        "rating": rating,
        "review_count": review_count,
        "description": description,
        "reviews": reviews,
    }
