# UR3 모델 출처

- 메시 `meshes/*.dae`: [ros-industrial/universal_robot](https://github.com/ros-industrial/universal_robot)
  `melodic-devel` 브랜치 `ur_description/meshes/ur3/visual/` (원본 그대로)
- `ur3.urdf`: 같은 패키지의 `urdf/inc/ur_macro.xacro` 를 `config/ur3/*.yaml` 값으로 펼쳐 이 프로젝트에서 작성
  (흡착 그리퍼 `tool_link` 는 추가)
- 라이선스: `ur_description/package.xml` 에 **BSD** 로 표기
  (저작자: Wim Meeussen, Kelsey Hawkins, Mathias Ludtke, Felix Messmer).
  재배포 시 이 출처 표기를 유지합니다.

Universal Robots 및 UR3 는 Universal Robots A/S 의 상표입니다. 이 프로젝트는 교육용 시각화에만 사용합니다.
