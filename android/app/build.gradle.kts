plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "com.isowhang.home"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.isowhang.home"
        minSdk = 26
        targetSdk = 35
        versionCode = (System.getenv("GITHUB_RUN_NUMBER") ?: "1").toInt()
        versionName = "1.0.${System.getenv("GITHUB_RUN_NUMBER") ?: "0"}"
    }

    // 업데이트 설치가 되려면 항상 같은 키로 서명해야 한다. 서명 키는 저장소에 넣지 말고 각자 만든다:
    //   keytool -genkeypair -v -keystore home-app.jks -alias home -keyalg RSA -keysize 2048 -validity 10000
    // 그리고 android/app/home-app.jks 에 두고 환경변수 HOME_APP_KEY_PASSWORD 에 비밀번호를 넣는다.
    // (GitHub Actions 에서는 저장소 Secrets: HOME_APP_KEYSTORE_BASE64, HOME_APP_KEY_PASSWORD)
    // 키가 없으면 디버그 키로 서명한다 (그 PC 에서만 같은 키).
    val keyFile = file("home-app.jks")
    val keyPass = System.getenv("HOME_APP_KEY_PASSWORD")
    signingConfigs {
        if (keyFile.exists() && keyPass != null) {
            create("home") {
                storeFile = keyFile
                storePassword = keyPass
                keyAlias = "home"
                keyPassword = keyPass
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("home") ?: signingConfigs.getByName("debug")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    buildFeatures {
        compose = true
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.12.01")
    implementation(composeBom)
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.material:material-icons-core")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
}
