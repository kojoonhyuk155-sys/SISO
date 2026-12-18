plugins {
    id("com.android.application") version "8.8.2" apply false
    id("org.jetbrains.kotlin.android") version "2.0.0" apply false
}

// 경로에 한글이 있으면 Windows에서 빌드 도구가 경로를 잘못 읽을 수 있어서, 빌드 결과물만 ASCII 경로에 둔다.
if (System.getProperty("os.name").startsWith("Windows") && rootDir.absolutePath.any { it.code > 127 }) {
    val key = Integer.toHexString(rootDir.absolutePath.hashCode())
    subprojects {
        layout.buildDirectory.set(File(gradle.gradleUserHomeDir, "siso-android-builds/$key/$name"))
    }
}

// 빌드한 APK 3개를 apk/ 폴더에 이름을 바꿔 모은다.
val sisoVersionName = providers.gradleProperty("sisoVersionName").get()

tasks.register<Copy>("collectApks") {
    dependsOn(":app:assembleCustomerDebug", ":app:assembleOwnerDebug", ":app:assembleCounterDebug")
    into(layout.projectDirectory.dir("apk"))
    listOf("customer", "owner", "counter").forEach { role ->
        from(project(":app").layout.buildDirectory.file("outputs/apk/$role/debug/app-$role-debug.apk")) {
            rename { "SISO-$role-$sisoVersionName.apk" }
        }
    }
}